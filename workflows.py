import asyncio
from datetime import timedelta
from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

# Import the activities, passing them through the sandbox
with workflow.unsafe.imports_passed_through():
    from activities import determine_next_service, deploy_service, run_gemini_agent, run_api_tests, cleanup_dev_environment, deploy_ui, merge_pr_to_main

@workflow.defn
class DeployCloudRunWorkflow:
    def __init__(self) -> None:
        print("DeployCloudRunWorkflow __init__ CALLED", flush=True)
        self._confirmed = False
        self._retry_requested = False
        self._state = {
            "api_changes_text": None,
            "steps": {
                "analyze_code": {"status": "PENDING", "error": None},
                "determine_service": {"status": "PENDING", "error": None},
                "wait_confirmation": {"status": "PENDING", "error": None},
                "deploy_dev": {"status": "PENDING", "error": None},
                "test_dev": {"status": "PENDING", "error": None},
                "deploy_dev_ui": {"status": "PENDING", "error": None},
                "wait_prod_confirmation": {"status": "PENDING", "error": None},
                "merge_pr": {"status": "PENDING", "error": None},
                "deploy_prod": {"status": "PENDING", "error": None},
                "test_prod": {"status": "PENDING", "error": None},
                "deploy_prod_ui": {"status": "PENDING", "error": None},
                "cleanup_dev": {"status": "PENDING", "error": None},
            },
            "next_name": None,
            "proposed_url": None,
            "pr_link": None,
            "branch_name": None,
            "test_files_content": None,
            "curl_commands": "",
            "test_logs": [],
            "prod_test_logs": [],
            "dev_ui_web": None,
            "dev_ui_apk": None,
            "prod_ui_web": None,
            "prod_ui_apk": None,
            "agent_plan_text": None,
            "metrics": None,
            "ui_changes": False
        }
        self._prod_confirmed = False
        self._conflict_resolved = False
        self._plan_approved = False
        self._new_prompt = None
        self._test_upload = True

    @workflow.run
    async def run(self, api_changes_text: str, base_name: str, repo_path: str, project: str, region: str) -> str:
        print("DeployCloudRunWorkflow run CALLED", flush=True)
        workflow.logger.info("Workflow run started!")
        self._state["api_changes_text"] = api_changes_text
        
        # Step 0: Determine next service name and URL
        while True:
            self._state["steps"]["determine_service"]["status"] = "IN_PROGRESS"
            try:
                next_name, proposed_url = await workflow.execute_activity(
                    determine_next_service, 
                    args=[base_name, project, region], 
                    start_to_close_timeout=timedelta(minutes=1),
                    retry_policy=RetryPolicy(maximum_attempts=1)
                )
                self._state["next_name"] = next_name
                self._state["proposed_url"] = proposed_url
                self._state["steps"]["determine_service"]["status"] = "SUCCESS"
                break
            except Exception as e:
                self._state["steps"]["determine_service"]["status"] = "ERROR"
                self._state["steps"]["determine_service"]["error"] = e.cause.message if isinstance(e, ActivityError) and e.cause else str(e)
                self._retry_requested = False
                await workflow.wait_condition(lambda: self._retry_requested)
                self._retry_requested = False

        # Step 1: Analyze and Modify Code using Gemini
        self._state["steps"]["analyze_code"]["status"] = "IN_PROGRESS"
        
        while True:
            self._state["steps"]["analyze_code"]["status"] = "IN_PROGRESS"
            try:
                print("Executing run_gemini_agent activity...", flush=True)
                workflow.logger.info("Executing run_gemini_agent activity...")
                branch_name, pr_link, test_files_content, curl_commands, agent_plan_text, metrics, ui_changes = await workflow.execute_activity(
                    run_gemini_agent,
                    args=[self._state["api_changes_text"], repo_path, proposed_url],
                    start_to_close_timeout=timedelta(minutes=15),
                    retry_policy=RetryPolicy(maximum_attempts=1)
                )
                self._state["branch_name"] = branch_name
                self._state["pr_link"] = pr_link
                self._state["test_files_content"] = test_files_content
                self._state["curl_commands"] = curl_commands
                self._state["agent_plan_text"] = agent_plan_text
                self._state["metrics"] = metrics
                self._state["ui_changes"] = ui_changes
                
                # Pause for User Approval
                self._state["steps"]["analyze_code"]["status"] = "WAITING_APPROVAL"
                self._plan_approved = False
                self._new_prompt = None
                
                await workflow.wait_condition(lambda: self._plan_approved or self._new_prompt is not None)
                
                if self._new_prompt is not None:
                    # User requested changes
                    self._state["api_changes_text"] = self._new_prompt
                    self._state["steps"]["analyze_code"]["status"] = "IN_PROGRESS"
                    continue
                
                # User approved
                self._state["steps"]["analyze_code"]["status"] = "SUCCESS"
                break
                
            except Exception as e:
                self._state["steps"]["analyze_code"]["status"] = "ERROR"
                self._state["steps"]["analyze_code"]["error"] = e.cause.message if isinstance(e, ActivityError) and e.cause else str(e)
                self._retry_requested = False
                await workflow.wait_condition(lambda: self._retry_requested)
                self._retry_requested = False


        
        # Step 2: Wait for confirmation signal
        self._state["steps"]["wait_confirmation"]["status"] = "WAITING"
        await workflow.wait_condition(lambda: self._confirmed)
        self._state["steps"]["wait_confirmation"]["status"] = "SUCCESS"
        
        # Step 3: Deploy to Dev
        while True:
            self._state["steps"]["deploy_dev"]["status"] = "IN_PROGRESS"
            try:
                result = await workflow.execute_activity(
                    deploy_service, 
                    args=[next_name, branch_name, repo_path, project, region], 
                    start_to_close_timeout=timedelta(minutes=15),
                    retry_policy=RetryPolicy(maximum_attempts=1)
                )
                self._state["steps"]["deploy_dev"]["status"] = "SUCCESS"
                break
            except Exception as e:
                self._state["steps"]["deploy_dev"]["status"] = "ERROR"
                self._state["steps"]["deploy_dev"]["error"] = e.cause.message if isinstance(e, ActivityError) and e.cause else str(e)
                self._retry_requested = False
                await workflow.wait_condition(lambda: self._retry_requested)
                self._retry_requested = False
            
        # Step 4: Run API Tests on Dev
        while True:
            self._state["steps"]["test_dev"]["status"] = "IN_PROGRESS"
            try:
                test_logs = await workflow.execute_activity(
                    run_api_tests,
                    args=[self._state["proposed_url"], repo_path, self._test_upload],
                    start_to_close_timeout=timedelta(minutes=15),
                    retry_policy=RetryPolicy(maximum_attempts=1)
                )
                self._state["test_logs"] = test_logs
                self._state["steps"]["test_dev"]["status"] = "SUCCESS"
                break
            except Exception as e:
                self._state["steps"]["test_dev"]["status"] = "ERROR"
                self._state["steps"]["test_dev"]["error"] = e.cause.message if isinstance(e, ActivityError) and e.cause else str(e)
                self._retry_requested = False
                await workflow.wait_condition(lambda: self._retry_requested)
                self._retry_requested = False

        # Step 4.1: Deploy Dev UI
        if self._state.get("ui_changes"):
            while True:
                self._state["steps"]["deploy_dev_ui"]["status"] = "IN_PROGRESS"
                try:
                    ui_service_name = f"{next_name}-ui"
                    web_link, apk_link = await workflow.execute_activity(
                        deploy_ui,
                        args=["dev", ui_service_name, self._state["proposed_url"], repo_path, project, region],
                        start_to_close_timeout=timedelta(minutes=15),
                        retry_policy=RetryPolicy(maximum_attempts=1)
                    )
                    self._state["dev_ui_web"] = web_link
                    self._state["dev_ui_apk"] = apk_link
                    self._state["steps"]["deploy_dev_ui"]["status"] = "SUCCESS"
                    break
                except Exception as e:
                    self._state["steps"]["deploy_dev_ui"]["status"] = "ERROR"
                    self._state["steps"]["deploy_dev_ui"]["error"] = e.cause.message if isinstance(e, ActivityError) and e.cause else str(e)
                    self._retry_requested = False
                    await workflow.wait_condition(lambda: self._retry_requested)
                    self._retry_requested = False
        else:
            self._state["steps"]["deploy_dev_ui"]["status"] = "SKIPPED"
            self._state["steps"]["deploy_dev_ui"]["error"] = "Skipped: No UI changes detected."

        # Step 5: Wait for Prod Confirmation
        self._state["steps"]["wait_prod_confirmation"]["status"] = "WAITING"
        await workflow.wait_condition(lambda: self._prod_confirmed)
        self._state["steps"]["wait_prod_confirmation"]["status"] = "SUCCESS"

        # Step 5.1: Merge PR to Main
        while True:
            self._state["steps"]["merge_pr"]["status"] = "IN_PROGRESS"
            try:
                merge_result = await workflow.execute_activity(
                    merge_pr_to_main,
                    args=[self._state["pr_link"], repo_path],
                    start_to_close_timeout=timedelta(minutes=2),
                    retry_policy=RetryPolicy(maximum_attempts=1)
                )
                if merge_result.get("status") == "conflict":
                    self._state["steps"]["merge_pr"]["status"] = "CONFLICT"
                    self._conflict_resolved = False
                    await workflow.wait_condition(lambda: self._conflict_resolved)
                    # continue to retry merge
                else:
                    self._state["steps"]["merge_pr"]["status"] = "SUCCESS"
                    break
            except Exception as e:
                self._state["steps"]["merge_pr"]["status"] = "ERROR"
                self._state["steps"]["merge_pr"]["error"] = e.cause.message if isinstance(e, ActivityError) and e.cause else str(e)
                self._retry_requested = False
                await workflow.wait_condition(lambda: self._retry_requested)
                self._retry_requested = False

        # Step 6: Deploy to Prod
        while True:
            self._state["steps"]["deploy_prod"]["status"] = "IN_PROGRESS"
            try:
                await workflow.execute_activity(
                    deploy_service, 
                    args=[base_name, "main", repo_path, project, region], 
                    start_to_close_timeout=timedelta(minutes=15),
                    retry_policy=RetryPolicy(maximum_attempts=1)
                )
                self._state["steps"]["deploy_prod"]["status"] = "SUCCESS"
                break
            except Exception as e:
                self._state["steps"]["deploy_prod"]["status"] = "ERROR"
                self._state["steps"]["deploy_prod"]["error"] = e.cause.message if isinstance(e, ActivityError) and e.cause else str(e)
                self._retry_requested = False
                await workflow.wait_condition(lambda: self._retry_requested)
                self._retry_requested = False

        # Step 7: Run API Tests on Prod
        prod_url = f"https://{base_name}-1059916488233.{region}.run.app"
        while True:
            self._state["steps"]["test_prod"]["status"] = "IN_PROGRESS"
            try:
                prod_test_logs = await workflow.execute_activity(
                    run_api_tests,
                    args=[prod_url, repo_path, self._test_upload],
                    start_to_close_timeout=timedelta(minutes=15),
                    retry_policy=RetryPolicy(maximum_attempts=1)
                )
                self._state["prod_test_logs"] = prod_test_logs
                self._state["steps"]["test_prod"]["status"] = "SUCCESS"
                break
            except Exception as e:
                self._state["steps"]["test_prod"]["status"] = "ERROR"
                self._state["steps"]["test_prod"]["error"] = e.cause.message if isinstance(e, ActivityError) and e.cause else str(e)
                self._retry_requested = False
                await workflow.wait_condition(lambda: self._retry_requested)
                self._retry_requested = False

        # Step 7.1: Deploy Prod UI
        if self._state.get("ui_changes"):
            while True:
                self._state["steps"]["deploy_prod_ui"]["status"] = "IN_PROGRESS"
                try:
                    ui_service_name = f"{base_name}-ui"
                    web_link, apk_link = await workflow.execute_activity(
                        deploy_ui,
                        args=["prod", ui_service_name, prod_url, repo_path, project, region],
                        start_to_close_timeout=timedelta(minutes=15),
                        retry_policy=RetryPolicy(maximum_attempts=1)
                    )
                    self._state["prod_ui_web"] = web_link
                    self._state["prod_ui_apk"] = apk_link
                    self._state["steps"]["deploy_prod_ui"]["status"] = "SUCCESS"
                    break
                except Exception as e:
                    self._state["steps"]["deploy_prod_ui"]["status"] = "ERROR"
                    self._state["steps"]["deploy_prod_ui"]["error"] = e.cause.message if isinstance(e, ActivityError) and e.cause else str(e)
                    self._retry_requested = False
                    await workflow.wait_condition(lambda: self._retry_requested)
                    self._retry_requested = False
        else:
            self._state["steps"]["deploy_prod_ui"]["status"] = "SKIPPED"
            self._state["steps"]["deploy_prod_ui"]["error"] = "Skipped: No UI changes detected."

        # Step 8: Cleanup Dev
        while True:
            self._state["steps"]["cleanup_dev"]["status"] = "IN_PROGRESS"
            try:
                await workflow.execute_activity(
                    cleanup_dev_environment,
                    args=[next_name, project, region],
                    start_to_close_timeout=timedelta(minutes=2),
                    retry_policy=RetryPolicy(maximum_attempts=1)
                )
                self._state["steps"]["cleanup_dev"]["status"] = "SUCCESS"
                return "Deployment pipeline fully completed."
            except Exception as e:
                self._state["steps"]["cleanup_dev"]["status"] = "ERROR"
                self._state["steps"]["cleanup_dev"]["error"] = e.cause.message if isinstance(e, ActivityError) and e.cause else str(e)
                self._retry_requested = False
                await workflow.wait_condition(lambda: self._retry_requested)
                self._retry_requested = False

    @workflow.signal
    async def confirm_deployment(self, test_upload: bool = True) -> None:
        self._confirmed = True
        self._test_upload = test_upload

    @workflow.signal
    async def retry_step(self) -> None:
        """Signal to retry the current step."""
        self._retry_requested = True

    @workflow.signal
    async def confirm_prod_deployment(self) -> None:
        """Signal to confirm the prod deployment."""
        self._prod_confirmed = True

    @workflow.signal
    async def resolve_conflict(self) -> None:
        """Signal that PR conflict has been manually resolved."""
        self._conflict_resolved = True

    @workflow.signal
    async def approve_plan(self) -> None:
        """Signal to approve the Gemini plan."""
        self._plan_approved = True

    @workflow.signal
    async def reject_plan(self, new_prompt: str) -> None:
        """Signal to reject the Gemini plan with a new prompt."""
        self._new_prompt = new_prompt

    @workflow.query
    def get_state(self) -> dict:
        """Query to get the detailed state of the workflow."""
        return self._state

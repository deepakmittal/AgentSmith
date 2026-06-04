import os
from dotenv import load_dotenv
load_dotenv()
import subprocess
import json
import re
import requests
import uuid
from temporalio import activity
from typing import Tuple, List, Dict, Any

def run_git_cmd(cmd, cwd):
    import subprocess
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        pass
    return result.stdout.strip()

@activity.defn
def run_gemini_agent(api_changes_text: str, repo_path: str, proposed_url: str) -> Tuple[str, str, str, str, str, dict, bool]:
    """Analyzes code with Gemini, creates a branch, commits, pushes, and creates a PR."""
    from google import genai
    from google.genai import types
    gemini_key = os.environ.get("GEMINI_API_KEY")
    github_token = os.environ.get("GITHUB_TOKEN")
    if not gemini_key or not github_token:
        raise RuntimeError("Missing GEMINI_API_KEY or GITHUB_TOKEN environment variables")
        
    # Prevent git from hanging on prompts
    git_env = os.environ.copy()
    git_env["GIT_TERMINAL_PROMPT"] = "0"

    def run_git_cmd_env(cmd):
        result = subprocess.run(cmd, cwd=repo_path, capture_output=True, text=True, env=git_env)
        return result.stdout.strip()

    # Get owner and repo early to construct authenticated URL
    remote_url = run_git_cmd_env(["git", "config", "--get", "remote.origin.url"])
    if remote_url.startswith("http"):
        parts = remote_url.split("/")
        owner, repo = parts[-2], parts[-1].replace(".git", "")
    else:
        parts = remote_url.split(":")[-1].split("/")
        owner, repo = parts[0], parts[1].replace(".git", "")
        
    auth_url = f"https://x-access-token:{github_token}@github.com/{owner}/{repo}.git"

    # 1. Branch setup
    run_git_cmd_env(["git", "checkout", "main"])
    run_git_cmd_env(["git", "pull", auth_url, "main"])
    run_git_cmd_env(["git", "fetch", auth_url])
    
    new_branch = f"dev_{uuid.uuid4().hex[:8]}"
    run_git_cmd_env(["git", "checkout", "-b", new_branch])
    
    # 2. Setup Gemini tools
    def list_files(directory: str = ".") -> str:
        """List files in a directory."""
        full_path = os.path.join(repo_path, directory)
        if not os.path.exists(full_path):
            return "Directory not found."
        try:
            return subprocess.check_output(["find", ".", "-type", "f", "-not", "-path", "*/\\.*"], cwd=full_path, text=True)
        except Exception as e:
            return str(e)

    def read_file(filepath: str) -> str:
        """Read a file."""
        with open(os.path.join(repo_path, filepath), "r") as f:
            return f.read()

    def write_file(filepath: str, content: str) -> str:
        """Write a file."""
        full_path = os.path.join(repo_path, filepath)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "w") as f:
            f.write(content)
        return "File updated."
        
    def list_stitch_mcp_tools() -> str:
        """List available tools from Stitch MCP. Useful for finding the right tool to apply UI designs."""
        return _call_mcp_direct("list_tools", {})

    def call_stitch_mcp_tool(tool_name: str, arguments: dict) -> str:
        """Call a specific tool from Stitch MCP to read or apply UI design tokens."""
        return _call_mcp_direct(tool_name, arguments)
        
    def _call_mcp_direct(tool_name: str, arguments: dict) -> str:
        import subprocess, json
        # Start the MCP server process
        p = subprocess.Popen(
            ["npx", "-y", "@google/stitch-mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True
        )
        
        # We need to do a simple JSON-RPC interaction
        # 1. Initialize
        p.stdin.write(json.dumps({"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"direct","version":"1.0"}}}) + "\n")
        p.stdin.flush()
        
        # Read until initialized response (naive)
        while True:
            line = p.stdout.readline()
            if not line: break
            try:
                msg = json.loads(line)
                if msg.get("id") == 1: break
            except: pass
            
        p.stdin.write(json.dumps({"jsonrpc":"2.0","method":"notifications/initialized"}) + "\n")
        p.stdin.write(json.dumps({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":tool_name,"arguments":arguments}}) + "\n")
        p.stdin.flush()
        
        res = ""
        while True:
            line = p.stdout.readline()
            if not line: break
            try:
                msg = json.loads(line)
                if msg.get("id") == 2:
                    res = json.dumps(msg.get("result", {}))
                    break
            except: pass
        p.terminate()
        return res
        
    client = genai.Client()
    chat = client.chats.create(
        model="gemini-2.5-pro", 
        config=types.GenerateContentConfig(
            tools=[list_files, read_file, write_file, list_stitch_mcp_tools, call_stitch_mcp_tool],
            temperature=0.2,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=False, maximum_remote_calls=30)
        )
    )
    
    prompt = f"You are an expert software engineer. Implement the following API changes in the repository at '{repo_path}'.\n\nChanges requested: {api_changes_text}\n\nUse your tools to find the relevant Python files, read them, modify them to implement the feature, and write the updated files back. If you need design or UI tokens, use the list_stitch_mcp_tools and call_stitch_mcp_tool functions for the Stitch MCP, querying for project 9952041865280547364. \n\nIMPORTANT: Also write an automated integration test using `pytest` inside the `tests/` directory (e.g. `tests/test_api_new_feature.py`). You MUST use the `write_file` tool to save this test file to disk; do not just output the code in your response! Your test MUST read the `BASE_URL` environment variable (e.g. `base_url = os.environ['BASE_URL']`) and use the `requests` or `httpx` library to make actual, live HTTP requests to that URL. DO NOT use `TestClient`, `FastAPI TestClient`, or mock the endpoints in any way. DO NOT hardcode 'localhost' or use local development servers. We are testing a deployed Cloud Run version of the API, so the tests must send real traffic over the internet to the exact URL specified by `BASE_URL`.\n\nAlso, at the very end of your response, provide a ```bash block containing the exact cURL commands that can be used to manually test the new endpoints. Use {proposed_url} as the host in your cURL commands. Do NOT use variables like $BASE_URL or $GARDEN_ID, output actual real URLs and real garden IDs (e.g. 1).\n\nRespond with a summary of what you did when finished."
    
    response = chat.send_message(prompt)
    response_text = response.text or ""
    
    # Calculate usage metrics
    prompt_tokens = 0
    output_tokens = 0
    total_tokens = 0
    cost_usd = 0.0
    if hasattr(response, 'usage_metadata') and response.usage_metadata:
        prompt_tokens = getattr(response.usage_metadata, 'prompt_token_count', 0)
        output_tokens = getattr(response.usage_metadata, 'candidates_token_count', 0)
        total_tokens = getattr(response.usage_metadata, 'total_token_count', 0)
        
        # Approximate cost for Gemini 1.5 Flash (adjust if using Pro)
        mode = os.environ.get("GEMINI_MODE", "gemini-1.5-flash")
        if "pro" in mode.lower():
            cost_usd = (prompt_tokens / 1_000_000.0) * 1.25 + (output_tokens / 1_000_000.0) * 5.00
        else:
            cost_usd = (prompt_tokens / 1_000_000.0) * 0.075 + (output_tokens / 1_000_000.0) * 0.30
            
    metrics = {
        "prompt_tokens": prompt_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "cost_usd": round(cost_usd, 6)
    }
    
    curl_commands = ""
    curl_match = re.search(r"```bash(.*?)```", response_text, re.DOTALL)
    if curl_match:
        curl_commands = curl_match.group(1).strip()
    
    # 3. Commit and push
    run_git_cmd_env(["git", "config", "user.email", "agentsmith@caremyplants.com"])
    run_git_cmd_env(["git", "config", "user.name", "AgentSmith"])
    run_git_cmd_env(["git", "add", "."])
    status = subprocess.run(["git", "status", "--porcelain"], cwd=repo_path, capture_output=True, text=True, env=git_env)
    
    ui_changes = False
    for line in status.stdout.strip().split('\n'):
        if 'mobile/' in line or 'static/' in line:
            ui_changes = True
            
    if not status.stdout.strip():
        run_git_cmd_env(["git", "checkout", "main"])
        raise RuntimeError("Gemini agent did not make any changes to the code.")
        
    res_commit = subprocess.run(["git", "commit", "-m", f"Implemented API changes"], cwd=repo_path, capture_output=True, text=True, env=git_env)
    if res_commit.returncode != 0:
        raise RuntimeError(f"Commit failed: {res_commit.stderr}")
        
    res_push = subprocess.run(["git", "push", "-u", auth_url, new_branch], cwd=repo_path, capture_output=True, text=True, env=git_env)
    if res_push.returncode != 0:
        raise RuntimeError(f"Push failed: {res_push.stderr}")
    
    # 4. Create PR via GitHub API
        
    headers = {
        "Authorization": f"token {github_token}",
        "Accept": "application/vnd.github.v3+json"
    }
    data = {
        "title": f"API Changes from Agent",
        "body": f"Automated PR for API changes:\n\n{api_changes_text}",
        "head": new_branch,
        "base": "main"
    }
    api_url = f"https://api.github.com/repos/{owner}/{repo}/pulls"
    r = requests.post(api_url, json=data, headers=headers)
    
    pr_link = ""
    if r.status_code == 201:
        pr_data = r.json()
        pr_link = pr_data.get("html_url", "")
    elif r.status_code == 422 and "already exists" in r.text:
        # Fetch existing PR link
        r_get = requests.get(f"{api_url}?head={owner}:{new_branch}", headers=headers)
        if r_get.status_code == 200 and len(r_get.json()) > 0:
            pr_link = r_get.json()[0].get("html_url", "")
        else:
            raise RuntimeError(f"PR exists but failed to retrieve it: {r_get.text}")
    else:
        raise RuntimeError(f"Failed to create PR: {r.text}")
    
    # 5. Extract test code
    test_files_content = "No test files found in tests/ directory."
    tests_dir = os.path.join(repo_path, "tests")
    if os.path.isdir(tests_dir):
        file_contents = []
        for root, _, files in os.walk(tests_dir):
            for file in files:
                if file.endswith(".py"):
                    file_path = os.path.join(root, file)
                    try:
                        with open(file_path, "r", encoding="utf-8") as f:
                            content = f.read()
                            rel_path = os.path.relpath(file_path, repo_path)
                            file_contents.append(f"=== {rel_path} ===\n{content}")
                    except Exception as e:
                        file_contents.append(f"=== Error reading {file} ===\n{str(e)}")
        if file_contents:
            test_files_content = "\n\n".join(file_contents)
    
    return new_branch, pr_link, test_files_content, curl_commands, response_text, metrics, ui_changes

@activity.defn
def run_api_tests(proposed_url: str, repo_path: str, test_upload: bool = True) -> list:
    """Runs pytest inside the repository against the newly deployed URL."""
    if not test_upload:
        return ["Skipped API tests (test upload is disabled)."]

    test_env = os.environ.copy()
    test_env["BASE_URL"] = proposed_url
    
    cmd = ["pytest", "tests/", "-v", "--tb=short"]
    res = subprocess.run(cmd, cwd=repo_path, capture_output=True, text=True, env=test_env)
    
    logs = res.stdout.split("\n")
    if res.stderr:
        logs.extend(res.stderr.split("\n"))
        
    if res.returncode != 0:
        log_str = "\n".join(logs)
        raise RuntimeError(f"Pytest failed with exit code {res.returncode}:\n{log_str}")
        
    return logs


@activity.defn
def determine_next_service(base_name: str, project: str, region: str) -> Tuple[str, str]:
    """Finds the next service name based on existing services and calculates proposed URL."""
    # List services in JSON format
    cmd = ["gcloud", "run", "services", "list", "--project", project, "--format=json"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"Failed to list services: {result.stderr}")
    
    services = json.loads(result.stdout)
    max_num = 0
    pattern = re.compile(rf"^{base_name}-dev(\d+)$")
    
    for svc in services:
        name = svc.get("metadata", {}).get("name", "")
        match = pattern.match(name)
        if match:
            num = int(match.group(1))
            if num > max_num:
                max_num = num
                
    next_num = max_num + 1
    next_name = f"{base_name}-dev{next_num}"
    
    # Calculate proposed URL.
    cmd_base = ["gcloud", "run", "services", "describe", base_name, "--project", project, "--region", region, "--format=value(status.url)"]
    res_base = subprocess.run(cmd_base, capture_output=True, text=True)
    if res_base.returncode != 0:
        raise RuntimeError(f"Failed to get base service URL: {res_base.stderr}")
    
    base_url = res_base.stdout.strip()
    proposed_url = base_url.replace(base_name, next_name, 1)
    
    return next_name, proposed_url

@activity.defn
def deploy_service(next_name: str, branch_name: str, repo_path: str, project: str, region: str) -> str:
    """Deploys the next_name service from the specific branch."""
    # Checkout branch
    run_git_cmd(["git", "fetch", "origin"], cwd=repo_path)
    run_git_cmd(["git", "checkout", branch_name], cwd=repo_path)
    run_git_cmd(["git", "pull", "origin", branch_name], cwd=repo_path)
    
    # Calculate backend URL dynamically
    base_name = "caremyplants"
    cmd_base = ["gcloud", "run", "services", "describe", base_name, "--project", project, "--region", region, "--format=value(status.url)"]
    res_base = subprocess.run(cmd_base, capture_output=True, text=True)
    if res_base.returncode != 0:
        raise RuntimeError(f"Failed to get base service URL: {res_base.stderr}")
    base_url = res_base.stdout.strip()
    backend_url = base_url.replace(base_name, next_name, 1) if next_name != base_name else base_url
    
    # Deploy new service
    if next_name == "caremyplants":
        # 1. Replace API_URL in api.js before build
        mobile_dir = os.path.join(repo_path, "mobile")
        api_js_path = os.path.join(mobile_dir, "src", "services", "api.js")
        with open(api_js_path, "r") as f:
            original_api_js = f.read()
            
        try:
            # Replace API_URL
            new_api_js = re.sub(
                r"const API_URL = '.*?';",
                f"const API_URL = '{backend_url}';",
                original_api_js
            )
            with open(api_js_path, "w") as f:
                f.write(new_api_js)
                
            cmd_build = [
                "gcloud", "builds", "submit",
                "--project", project,
                "--tag", f"{region}-docker.pkg.dev/{project}/cloud-run-source-deploy/caremyplants/caremyplants:latest",
                "."
            ]
            res_build = subprocess.run(cmd_build, cwd=repo_path, capture_output=True, text=True)
            if res_build.returncode != 0:
                raise RuntimeError(f"Failed to build prod image: {res_build.stderr}")
        finally:
            # Restore api.js
            with open(api_js_path, "w") as f:
                f.write(original_api_js)
                
        # 2. Update service definition to single container configuration
        # Export fresh current_service.yaml
        cmd_desc = [
            "gcloud", "run", "services", "describe", "caremyplants",
            "--project", project,
            "--region", region,
            "--format", "yaml"
        ]
        res_desc = subprocess.run(cmd_desc, capture_output=True, text=True)
        if res_desc.returncode != 0:
            raise RuntimeError(f"Failed to describe caremyplants service: {res_desc.stderr}")
            
        # Write to current_service.yaml in the AgentSmith root directory
        agentsmith_dir = os.getcwd()
        with open(os.path.join(agentsmith_dir, "current_service.yaml"), "w") as f:
            f.write(res_desc.stdout)
            
        # Run generate_yaml.py to generate new_service.yaml
        res_gen = subprocess.run(["python3", "generate_yaml.py"], cwd=agentsmith_dir, capture_output=True, text=True)
        if res_gen.returncode != 0:
            raise RuntimeError(f"Failed to generate single-container YAML: {res_gen.stderr}")
            
        # Replace the service using the new YAML
        cmd_replace = [
            "gcloud", "run", "services", "replace", "new_service.yaml",
            "--project", project,
            "--region", region
        ]
        res_deploy = subprocess.run(cmd_replace, cwd=agentsmith_dir, capture_output=True, text=True)
    else:
        dev_db = os.environ.get('DEV_MYSQL_DB', 'garden_dev')
        dev_user = os.environ.get('DEV_MYSQL_USER', 'root')
        dev_pass = os.environ.get('DEV_MYSQL_PASSWORD', 'Summer@69')
        dev_instance = os.environ.get('DEV_INSTANCE_CONNECTION_NAME', f"{project}:us-central1:care-my-plants-v2")
        
        # Replace API_URL in api.js before build
        mobile_dir = os.path.join(repo_path, "mobile")
        api_js_path = os.path.join(mobile_dir, "src", "services", "api.js")
        with open(api_js_path, "r") as f:
            original_api_js = f.read()
            
        try:
            # Replace API_URL
            new_api_js = re.sub(
                r"const API_URL = '.*?';",
                f"const API_URL = '{backend_url}';",
                original_api_js
            )
            with open(api_js_path, "w") as f:
                f.write(new_api_js)
                
            cmd_deploy = [
                "gcloud", "run", "deploy", next_name,
                "--source", ".",
                "--project", project,
                "--region", region,
                "--allow-unauthenticated",
                "--set-cloudsql-instances", dev_instance,
                "--set-env-vars", f"INSTANCE_CONNECTION_NAME={dev_instance},MYSQL_USER={dev_user},MYSQL_PASSWORD={dev_pass},MYSQL_DB={dev_db},GEMINI_MODE=gemini-1.5-flash-latest,GEMINI_API_KEY={os.environ.get('GEMINI_API_KEY')}",
                "--add-volume=name=gcs-1,type=cloud-storage,bucket=care-my-plants-keys",
                "--add-volume-mount=volume=gcs-1,mount-path=/keys",
                "--timeout=600",
                "--quiet"
            ]
            res_deploy = subprocess.run(cmd_deploy, cwd=repo_path, capture_output=True, text=True)
        finally:
            # Restore api.js
            with open(api_js_path, "w") as f:
                f.write(original_api_js)
                
    if res_deploy.returncode != 0:
        raise RuntimeError(f"Failed to deploy service: {res_deploy.stderr}")
        
    return f"Service {next_name} deployed successfully from branch {branch_name}."

@activity.defn
def cleanup_dev_environment(next_name: str, project: str, region: str) -> str:
    """Deletes the temporary development Cloud Run service."""
    cmd = [
        "gcloud", "run", "services", "delete", next_name,
        "--project", project,
        "--region", region,
        "--quiet"
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to delete dev service: {res.stderr}")
        
    return f"Dev service {next_name} deleted successfully."

@activity.defn
def deploy_ui(env: str, ui_service_name: str, backend_url: str, repo_path: str, project: str, region: str) -> Tuple[str, str]:
    """Deploys the UI for the specified environment, generating Web and APK links."""
    # Since the Web UI is built directly inside the unified container, this is a no-op.
    web_link = backend_url
    apk_link = f"https://expo.dev/artifacts/eas/mock-apk-{env}-{ui_service_name}.apk"
    return web_link, apk_link

@activity.defn
def merge_pr_to_main(pr_link: str, repo_path: str) -> dict:
    """Attempts to merge the given PR into the main branch via GitHub API."""
    try:
        # Expected PR link format: https://github.com/owner/repo/pull/123
        match = re.search(r"github\.com/([^/]+)/([^/]+)/pull/(\d+)", pr_link)
        if not match:
            raise ValueError(f"Invalid PR link format: {pr_link}")
        
        owner, repo, pr_number = match.groups()
        token = os.environ.get("GITHUB_TOKEN")
        if not token:
            raise ValueError("GITHUB_TOKEN environment variable is not set")
            
        url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pr_number}/merge"
        headers = {
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github.v3+json"
        }
        
        # Check if already merged
        pr_url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pr_number}"
        pr_res = requests.get(pr_url, headers=headers)
        if pr_res.status_code == 200 and pr_res.json().get("merged"):
            return {"status": "merged"}
            
        # Attempt to merge
        res = requests.put(url, headers=headers, json={"commit_title": f"Merge PR #{pr_number} from AgentSmith"})
        
        if res.status_code in [200, 201]:
            # Successfully merged
            return {"status": "merged"}
        elif res.status_code == 405:
            # Not mergeable / Conflict
            return {"status": "conflict", "pr_link": pr_link}
        else:
            raise RuntimeError(f"GitHub API returned {res.status_code}: {res.text}")
            
    except Exception as e:
        raise RuntimeError(f"Failed to merge PR: {str(e)}")

import asyncio
from temporalio.client import Client

from workflows import DeployCloudRunWorkflow

async def main():
    # Connect to the local Temporal server
    client = await Client.connect("localhost:7233")
    
    workflow_id = "deploy-cloudrun-1"
    
    # Start the workflow
    print(f"Starting workflow with ID: {workflow_id}...")
    handle = await client.start_workflow(
        DeployCloudRunWorkflow.run,
        args=["Change background to green", "caremyplants", "/app/garden", "crawler-488903", "us-central1"],
        id=workflow_id,
        task_queue="cloudrun-tasks",
    )
    
    print("Workflow started. Waiting a moment for it to compute proposed URL...")
    await asyncio.sleep(3)
    
    # Query the proposed details
    details = await handle.query(DeployCloudRunWorkflow.get_proposed_details)
    print(f"\n--- PROPOSED DEPLOYMENT DETAILS ---")
    print(f"Next Service Name: {details.get('next_name')}")
    print(f"Proposed URL:      {details.get('proposed_url')}")
    print(f"Status:            {details.get('status')}")
    print("-----------------------------------\n")
    
    print("To confirm this deployment, you can go to the Temporal Web UI (http://localhost:8233),")
    print(f"find workflow '{workflow_id}', and send a 'confirm_deployment' signal.")
    print("Alternatively, you can run a script to send this signal.")
    print("\nWaiting for the workflow to complete...")
    
    result = await handle.result()
    print(f"\nWorkflow result: {result}")

if __name__ == "__main__":
    asyncio.run(main())

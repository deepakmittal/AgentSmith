import asyncio
from temporalio.client import Client

from workflows import GreetingWorkflow

async def main():
    # Connect to the local Temporal server
    client = await Client.connect("localhost:7233")
    
    # Execute the workflow
    print("Executing workflow...")
    result = await client.execute_workflow(
        GreetingWorkflow.run,
        "Agent Smith",
        id="greeting-workflow-1",
        task_queue="greeting-tasks",
    )
    
    print(f"Workflow result: {result}")

if __name__ == "__main__":
    asyncio.run(main())

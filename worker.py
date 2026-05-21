import asyncio
from temporalio.client import Client
from temporalio.worker import Worker

from workflows import GreetingWorkflow
from activities import say_hello

async def main():
    # Connect to the local Temporal server
    client = await Client.connect("localhost:7233")
    
    # Run the worker
    worker = Worker(
        client,
        task_queue="greeting-tasks",
        workflows=[GreetingWorkflow],
        activities=[say_hello],
    )
    print("Starting worker on task queue: greeting-tasks...")
    await worker.run()

if __name__ == "__main__":
    asyncio.run(main())

from datetime import timedelta
from temporalio import workflow

# Import the activity, passing it through the sandbox
with workflow.unsafe.imports_passed_through():
    from activities import say_hello

@workflow.defn
class GreetingWorkflow:
    @workflow.run
    async def run(self, name: str) -> str:
        """A simple workflow that executes the say_hello activity."""
        return await workflow.execute_activity(
            say_hello, name, start_to_close_timeout=timedelta(seconds=10)
        )

from temporalio import activity

@activity.defn
async def say_hello(name: str) -> str:
    """A simple activity that says hello."""
    return f"Hello, {name}!"

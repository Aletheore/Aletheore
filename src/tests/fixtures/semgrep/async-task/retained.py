async def start(worker):
    task = asyncio.create_task(worker())
    return task

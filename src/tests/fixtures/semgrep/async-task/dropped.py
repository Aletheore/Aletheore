async def start(worker):
    # ruleid-next-line: python-dropped-async-task
    asyncio.create_task(worker())

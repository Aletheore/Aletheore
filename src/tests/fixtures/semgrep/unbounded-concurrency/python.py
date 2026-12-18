await asyncio.gather(*awaitables)  # ruleid: python-unbounded-concurrent-fanout

async with semaphore:
    await process_one(item)

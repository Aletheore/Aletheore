await asyncio.gather(*awaitables)  # ruleid: python-unbounded-concurrent-fanout
await asyncio.wait(awaitables)  # ruleid: python-unbounded-concurrent-fanout
for task in asyncio.as_completed(awaitables):  # ruleid: python-unbounded-concurrent-fanout
    await task

async with semaphore:
    await process_one(item)

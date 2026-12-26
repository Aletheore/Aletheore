await asyncio.gather(*awaitables)  # ruleid: python-unbounded-concurrent-fanout
for task in asyncio.as_completed(awaitables):  # ruleid: python-unbounded-concurrent-fanout
    await task

for item in items:
    asyncio.create_task(process_item(item))  # ruleid: python-unbounded-concurrent-fanout

async with asyncio.TaskGroup() as group:
    for item in items:
        group.create_task(process_item(item))  # ruleid: python-unbounded-concurrent-fanout

await asyncio.wait(tasks)  # ok: python-unbounded-concurrent-fanout

async with semaphore:
    await process_one(item)

async with asyncio.TaskGroup() as group:
    group.create_task(one())
    for item in items:
        print(item)  # ok: python-unbounded-concurrent-fanout

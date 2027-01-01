async def wait_for_result():
    time.sleep(1)  # ruleid: python-blocking-call-in-async
    requests.get(url)  # ruleid: python-blocking-call-in-async
    await asyncio.sleep(1)

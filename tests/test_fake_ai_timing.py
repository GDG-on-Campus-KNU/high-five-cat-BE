import asyncio

from mocks import ai_server


def test_boots_again_once_idle_timeout_has_elapsed(monkeypatch):
    now = 0.0
    delays = []

    async def sleep(delay):
        nonlocal now
        delays.append(delay)
        now += delay

    monkeypatch.setattr(ai_server, "monotonic", lambda: now)
    monkeypatch.setattr(ai_server, "sleep", sleep)

    async def requests():
        nonlocal now
        timing = ai_server.FakeAITiming(10, 1, 300)
        await timing.wait_for_inference()
        now += 299
        await timing.wait_for_inference()
        now += 300
        await timing.wait_for_inference()

    asyncio.run(requests())
    assert delays == [11, 1, 11]


def test_overlapping_requests_share_boot_and_keep_the_server_warm(monkeypatch):
    now = 0.0
    monkeypatch.setattr(ai_server, "monotonic", lambda: now)

    async def requests():
        nonlocal now
        started = asyncio.Queue()
        finish = asyncio.Event()

        async def sleep(delay):
            started.put_nowait(delay)
            await finish.wait()

        monkeypatch.setattr(ai_server, "sleep", sleep)
        timing = ai_server.FakeAITiming(10, 1, 300)
        async with asyncio.timeout(1), asyncio.TaskGroup() as tasks:
            tasks.create_task(timing.wait_for_inference())
            assert await started.get() == 11
            now += 2
            tasks.create_task(timing.wait_for_inference())
            assert await started.get() == 9
            now += 301
            tasks.create_task(timing.wait_for_inference())
            assert await started.get() == 1
            finish.set()

    asyncio.run(requests())

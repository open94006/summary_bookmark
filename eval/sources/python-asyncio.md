Python asyncio pitfalls and patterns

RuntimeError: This event loop is already running appears when you call asyncio.run() or loop.run_until_complete() from code that is already inside a running event loop. The classic place to hit it is a Jupyter notebook, because the notebook kernel runs its own loop. In a notebook, simply use await at the top level of a cell instead. The nest_asyncio package works around the error by patching the loop to be re-entrant, but it hides the design problem rather than fixing it.

asyncio.run(), available since Python 3.7, creates a fresh event loop, runs one coroutine to completion and then closes the loop. It is meant to be called once, at the entry point of the program. Calling it repeatedly inside a library function, or from several threads, is a sign that the async boundary is in the wrong place.

The most common performance bug is a blocking call inside a coroutine. time.sleep(), requests.get() or a heavy CPU loop freezes the entire event loop, so every other task stops too. Use await asyncio.sleep(), an async HTTP client such as httpx.AsyncClient or aiohttp, or push the blocking function to a worker thread with await asyncio.to_thread(func, *args), which was added in Python 3.9. Setting the environment variable PYTHONASYNCIODEBUG=1 turns on debug mode, which logs every callback that takes longer than 100 milliseconds (the slow_callback_duration setting).

Python 3.11 introduced asyncio.TaskGroup for structured concurrency. If one task in the group raises, the remaining tasks are cancelled and the errors are raised together as an ExceptionGroup, which you handle with the except* syntax. asyncio.gather behaves differently: with the default return_exceptions=False it propagates the first exception to the caller, but the other tasks keep running in the background, which is easy to forget.

Also new in 3.11 is the asyncio.timeout() context manager: async with asyncio.timeout(5): wraps a block and raises TimeoutError if it takes longer than five seconds. It replaces many uses of asyncio.wait_for and composes better with nested timeouts.

The warning "Task was destroyed but it is pending!" means a task object was garbage-collected before it finished. The event loop only keeps a weak reference to tasks created with asyncio.create_task, so a fire-and-forget task can disappear. Keep a strong reference, for example by adding the task to a set and removing it in a done callback with task.add_done_callback(tasks.discard).

To avoid opening thousands of sockets at once, wrap each request in an asyncio.Semaphore(10) so at most ten run concurrently. For raw speed, uvloop is a drop-in replacement event loop built on libuv. Python 3.12 added asyncio.eager_task_factory, which starts running a task synchronously when it is created and can cut overhead for tasks that finish without awaiting.

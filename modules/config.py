from collections import defaultdict
import asyncio


address_locks = defaultdict(asyncio.Lock)

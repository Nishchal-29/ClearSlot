"""Shared OpenAQ quota for all workers using the project's API key."""

import asyncio
from math import ceil
from time import time

from botocore.exceptions import ClientError

from .repository import condition_failed, values


class DynamoRateGate:
    key = {"station_id": "__quota#openaq"}

    def __init__(self, repository, requests_per_minute, *, clock=time, wait=asyncio.sleep):
        self.repository = repository
        self.interval_ms = ceil(60_000 / requests_per_minute)
        self.clock, self.wait = clock, wait

    def extend(self, after, deadline):
        try:
            self.repository.client.update_item(
                TableName=self.repository.station_table, Key=values(self.key),
                UpdateExpression="SET next_at=:deadline",
                ConditionExpression="attribute_not_exists(next_at) OR next_at<=:after",
                ExpressionAttributeValues=values({":after": after, ":deadline": deadline}),
            )
            return True
        except ClientError as error:
            if condition_failed(error):
                return False
            raise

    async def acquire(self):
        while True:
            record = await asyncio.to_thread(self.repository.item, self.repository.station_table, self.key)
            current = int(self.clock() * 1_000)
            remaining = int(record.get("next_at", 0)) - current
            if remaining > 0:
                await self.wait(remaining / 1_000)
                continue
            if await asyncio.to_thread(self.extend, current, current + self.interval_ms):
                return
            await self.wait(0.02)

    async def pause(self, seconds):
        deadline = ceil((self.clock() + seconds) * 1_000)
        await asyncio.to_thread(self.extend, deadline, deadline)

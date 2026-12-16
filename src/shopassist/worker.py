"""Run a Temporal worker: python -m shopassist.worker"""

from __future__ import annotations

import asyncio
import logging
import os

from temporalio.client import Client
from temporalio.worker import Worker

from shopassist.activities import Services, ShopActivities
from shopassist.codec import data_converter
from shopassist.workflow import TASK_QUEUE, ShoppingSessionWorkflow


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    client = await Client.connect(os.environ.get("TEMPORAL_ADDRESS", "localhost:7233"),
                                  namespace=os.environ.get("TEMPORAL_NAMESPACE", "default"),
                                  data_converter=data_converter())
    acts = ShopActivities(Services.build())
    worker = Worker(client, task_queue=TASK_QUEUE, workflows=[ShoppingSessionWorkflow], activities=acts.all(),
                    max_concurrent_activities=int(os.environ.get("SHOPASSIST_MAX_ACTIVITIES", "50")))
    logging.info("worker running on task queue %s with backend %s", TASK_QUEUE, acts.s.backend)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())

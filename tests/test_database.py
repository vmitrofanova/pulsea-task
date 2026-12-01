from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context

from sqlalchemy import select

from app.database import PLANS, initialize_database, make_engine
from app.models import Plan


def initialize_in_process(url, barrier):
    engine = make_engine(url)
    try:
        barrier.wait(timeout=15)
        initialize_database(engine)
        with engine.connect() as connection:
            return connection.execute(select(Plan).order_by(Plan.id)).mappings().all()
    finally:
        engine.dispose()


def test_concurrent_process_startup(tmp_path):
    url = f"sqlite:///{tmp_path / 'startup.db'}"
    context = get_context("spawn")
    with context.Manager() as manager:
        barrier = manager.Barrier(2)
        with ProcessPoolExecutor(max_workers=2, mp_context=context) as pool:
            futures = [pool.submit(initialize_in_process, url, barrier) for _ in range(2)]
            for future in futures:
                assert future.result(timeout=30) == PLANS

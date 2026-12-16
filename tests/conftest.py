import pytest

from shopassist.activities import DirectActivities, Services, ShopActivities


@pytest.fixture(scope="session")
def services() -> Services:
    return Services.build("rules")


@pytest.fixture()
def acts(services: Services) -> DirectActivities:
    return DirectActivities(ShopActivities(services))

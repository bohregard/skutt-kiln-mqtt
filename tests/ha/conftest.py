import pytest


@pytest.fixture
def expected_lingering_timers() -> bool:
    """The HA MQTT client keeps a periodic timer after the test. HA's own MQTT tests permit it too."""
    return True

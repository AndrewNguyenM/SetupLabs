import pytest

from setuplabs import aero, synthetic
from setuplabs.report import fit_car


@pytest.fixture(scope="session")
def sweep():
    return synthetic.sweep()


@pytest.fixture(scope="session")
def fits(sweep):
    return {a: aero.fit_axle(sweep, a) for a in aero.AXLES}


@pytest.fixture(scope="session")
def aero_map(sweep, fits):
    return aero.AeroMap(aero.collect(sweep, fits))


@pytest.fixture(scope="session")
def fitted(sweep, fits, aero_map):
    """(car, track, aero table) recovered from telemetry alone."""
    return fit_car(sweep, fits, aero_map, [synthetic.lap(run_id="base", seed=100)])

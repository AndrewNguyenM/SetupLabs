# SetupLabs

Finds iRacing car setup changes that telemetry can justify, and says "keep your setup" when it can't.

The first target is the McLaren 720S GT3 EVO at Spa. The method: measure the car's downforce from
how far its springs are squashed, feed that into a lap simulator, search for a faster setup, then try
to reject whatever the search finds. The idea comes from
[Aidan Shadbolt's video](https://www.youtube.com/watch?v=-4Q1kPzXngc).

## Status

There are no McLaren laps at Spa yet, so **nothing here has recommended a setup for a real car**.

| Part | Checked on |
| --- | --- |
| Garage61 lap files | Real laps |
| Garage HTML exports | Real exports from other cars, not the McLaren |
| `.ibt` telemetry | Files made by the tests, not yet one from iRacing |
| Braking and grip check | Real laps |
| Spring calibration and downforce | Real laps for level, synthetic for the map |
| Lap simulator and optimizer | Synthetic car only |

## Use

```
pip install -e ".[dev]"
setuplabs demo                      # the whole method on a made-up car with a known answer
setuplabs import setup.htm run.ibt  # add files to a local database in data/
setuplabs grip lap.csv              # is braking leaving grip unused?
setuplabs noise run.ibt             # how small a gain can your laps show?
setuplabs aero run.ibt              # spring calibration, and is there enough ride-height variety?
pytest
```

Lap files, setups and the database are ignored by git. This repository is public, so keep them out.

## When it says no

A change is only suggested for a test drive if all of these hold:

- The gain is at least 0.1 s, and more than the driver's lap-time noise.
- The gain survives on other aero maps that fit the data equally well.
- The simulator was within 0.3 s on sessions it had not seen.
- The ride heights it needs have been driven, and front and rear were moved independently.
- No similar setup has already been driven and found slower.
- The spring calibration gives believable downforce.

## Known limits

- The simulator has no body roll. It cannot judge anti-roll bars, dampers, camber, toe or the
  differential, so it never proposes them. It does not model wing changes yet either.
- Springs are assumed linear. Running on the bump rubbers is flagged, not modelled.
- Centre-of-gravity height, the tyre's share of ride-height movement and the front weight share are
  assumed values in `lapsim.py` and `cli.py`. A garage export should replace the last one.
- Curvature includes banking at the speed the reference lap was driven.

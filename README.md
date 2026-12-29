# SetupLabs

Finds iRacing car setup changes that telemetry can justify, and says "keep your setup" when it can't.

The first target is the McLaren 720S GT3 EVO at Spa. The method: measure the car's downforce from
how far its springs are squashed, feed that into a lap simulator, search for a faster setup, then try
to reject whatever the search finds. The idea comes from
[Aidan Shadbolt's video](https://www.youtube.com/watch?v=-4Q1kPzXngc).

## Status

The tool has been run on real McLaren telemetry from several tracks, though not Spa. It has **not yet
found a setup change it can justify**, because the ride heights in normal laps barely vary.

| Part | Checked on |
| --- | --- |
| Garage61 lap files | Real laps |
| `.ibt` telemetry and the setup inside it | 33 real files |
| Garage HTML exports | Real exports from other cars, not the McLaren |
| Braking and grip check | Real laps |
| Spring calibration and downforce level | Real laps, and close to iRacing's own front/rear figure |
| Downforce map against ride height | Synthetic car only: real laps do not vary enough |
| Lap simulator | Real laps, but up to 1.5 s off on tracks it was not fitted to |
| Driving coach | Real laps from 4 cars. Its advice has not been tested by driving it yet |
| Comparison with another lap | Real Garage 61 laps, but only the driver's own so far |
| Setup guide | Published advice, not proven on laps. Tests compared on real laps from one setup |
| App | 33 real files from 7 cars, in Chromium on Linux. Not yet on Windows |
| Website with accounts | In a container like the real server, with real files. Not yet on Fly.io |
| Optimizer | Suggests changes on a synthetic car, refuses on the real one |

## The app

You need [Python](https://www.python.org/downloads/) 3.11 or newer. In a terminal, from this folder:

```
pip install -e .
setuplabs app
```

If Windows says it can't find `setuplabs`, use `python -m setuplabs.cli app` instead.

It opens in your browser and lists every `.ibt` file in iRacing's telemetry folder. Pick a car and a
track, then press Analyze. That usually takes a minute or two the first time and is remembered after that.

- **Result**: what to do, a replay of your best lap, where you lose time corner by corner against your
  own best passes, and how you use the brakes in each zone.
- **Driving**: your weakest corners, how good your braking is in each one, and what to try. A
  close-up map marks where you brake, turn in and get back to full throttle, and replays your quickest and
  a typical pass in real time. Advice is marked as shown by your own laps or as general driving advice.
  Add a Garage 61 lap (`.csv`) from a faster driver on the Files screen to see where they gain on you
  and what they do differently there.
- **Laps**: any lap against your best, as charts or as a race on the map.
- **Setup**: every check each idea passed or failed, and which garage settings can be judged at all.
- **Guide**: say what the car is doing and get changes to try, taken from published setup guides. These
  are general advice, not results. A guided test drive (your setup, the change, your setup again) then
  shows whether one works for you. It can also test a whole setup, such as one you bought, the same way.
  You can compare any two setups' settings too.
- **Files**: what you have driven. Files from elsewhere can be added here, and removed again.

Everything stays on your computer. The app only answers requests from the computer it runs on, never
writes to the telemetry folder, and keeps its own files in `.setuplabs` in your home folder. Use
`--folder` if your telemetry is somewhere else. One analysis reads at most 20 files of a car, starting
with the track you picked.

## As a website

SetupLabs can also run on a server, where people sign up with their email address and each have a private
library. [HOSTING.md](HOSTING.md) says how to put it online.

## Command line

```
pip install -e ".[dev]"
setuplabs app                       # the app described above
setuplabs demo                      # the whole method on a made-up car with a known answer
setuplabs import setup.htm run.ibt  # add files to a local database in data/
setuplabs analyse --track Fuji *.ibt  # all of one car's files, judged for one track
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
- Centre-of-gravity height and the tyre's share of ride-height movement are assumed values in
  `lapsim.py`.
- The driving coach's advice compares a driver with themselves. A corner that is always driven equally
  badly can look fine unless a faster lap is added. The lines between good and bad braking are rules of thumb.
- A Garage 61 lap file doesn't say which setup, fuel or weather it was driven with, so part of a gap
  can come from those. Its car, track and lap time are only in the file's name, so don't rename it.
- The guide can't read `.sto` files, because iRacing encrypts them. Open one in iRacing's garage, export
  it, and add the `.htm` file. The names and units in an export have not been checked for every car.
- A test of a whole setup can't say which of its settings helped. The setup under test is the one driven
  most since the test began, other than your own.
- An `.ibt` file holds one setup. A setup changed in the middle of a recording is not noticed.
- Curvature includes banking at the speed the reference lap was driven.

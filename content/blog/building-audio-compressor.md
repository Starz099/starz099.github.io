---
title: "Building a Dynamic Audio Compressor for Blender"
date: 2026-12-09
description: "In this blog, I share how I ended up doing audio programming for the first time and building a dynamic compressor for Blender. I picked up a halted PR, rewrote the effect in Audaspace, and then built the full Blender modifier on top. Everything here is my understanding, so corrections are welcome."
---

So, it all started when I began contributing to Blender. I was amazed by and appreciated the software for years but never had the guts to try to build the software and explore the architecture/ codebase. After failing 2 times building an AI video editor kind of app, I decided to look into the codebase of Blender and its video sequencer. To get more familiar with Blender, I started picking up simple-looking issues and bug reports, mostly crash fixes, some UI fixes and some logical/ data copy bugs. Most of these felt very intuitive to solve.
And I also felt that “The Blender codebase is really not as scary as I had anticipated.”

Since I was interested in the Video Sequencer, I started attending their meetings regularly to learn and coordinate with the maintainers. In the VSE wishlist 2026, the point about adding new sound modifiers caught my eye. I checked the progress and found a halted PR for the compressor, so I messaged there asking if I could take it over.

A couple of weeks later I got the go-ahead. But, I had never done any audio programming before this. After some reading, watching videos and some talking with AI, I got to know that a lot of applications use peak-detector-based compression, while the halted PR was RMS-based. So I fixed a few bugs and nits, addressed the maintainer's review, and opened a new PR.

But Joerg (the maintainer) then suggested that the compressor should be simpler and more modular, since the existing approach was a bit rigid, complex and too specific/ less popular. So now I had to create a Compressor Effect for Audaspace from scratch, this time using the peak detector and keeping it as modular as possible.

So, over 3 weeks and 3 PRs, with Joerg’s suggestions and reviews along the way, we ended up with a system ready for the Blender side. And that part is fairly simple, mostly exposing the parameters of the Compressor effect from Audaspace and wiring up its peak detector as the sidechain.

## Results

![Results](/images/blog/building-audio-compressor/results.png)

The tracks above show the same audio before and after compression: the first pair is a bursty signal and the second is a drum loop, with the compressed versions visibly tamer than their inputs. The last pair shows a song clip with and without the Audaspace compressor applied.

---

So here’s what I learnt about Compressors and how to make one:

As the name suggests, a dynamic audio compressor is a device/ effect that alters the sound to reduce the range of sound levels in a signal, i.e. lowering the difference between the loudest and the quietest parts. It doesn’t do this by muting anything or throwing away the quiet parts; instead, it turns the sound down whenever it goes above a certain level, and does it gradually so it doesn’t break the continuity of the sound.

A compressor has mainly 6 controls; let's go over them one by one.

- `Threshold (dB)`: Signal level above which compression starts.
- `Ratio`: Ratio by which the signal is reduced once it exceeds the threshold.
- `Knee (dB)`: Transition width around threshold (0 dB for hard knee).
- `Attack (ms)`: Time for compression to apply once threshold is exceeded.
- `Release (ms)`: Time for compression to stop after signal drops below threshold.
- `Makeup Gain (dB)`: Gain added to compensate for compressed volume.

A lot of audio software/ libraries follow this convention of taking the ratio as an input parameter, and Audaspace does too. Internally it also takes threshold, knee and makeup gain as ratios, and attack/release in seconds; the units above are just what a user sees. So when this compressor effect is initialised, the first step is to convert these into the form we actually use for processing, and store them for the rest of the effect’s life.

The effect takes a sound signal as input and outputs a compressed one.

This stream is made of sound frames. You can think of a frame as a snapshot of all channel levels at one moment. This series of frames combined makes the sound signal.

Next we need to detect the level we’ll compare against the threshold, since that’s what decides whether we compress or not. Here we use a peak-based detector. To keep things modular, we made the detector a separate effect class too, so it can later be swapped for an RMS detector or anything else.

The detector gives us a mono signal, where each frame has a single channel holding the peak for that frame. To build it, we go over every frame, look at all its channels, find the loudest level, and put that into a mono signal in the same order as the input frames.

After peak detection comes attack and release smoothing.

If we applied the full compression the moment the level crossed the threshold, it would be a sudden change that wouldn’t sound good. That’s where attack and release come in. They control how fast we move toward the target compression set by the ratio (attack), or back toward no compression when the level drops below the threshold (release).

<img src="/images/blog/building-audio-compressor/attack-release.png" alt="Attack and release ranges around the threshold" class="post-image-small" loading="lazy" />

In the graph, the level rises over the attack time and falls back over the release time once the sound goes quiet.

The detector gives us the peak level for each frame, so we compare it against the threshold and work out how much reduction we need:

```
target_reduction = (level - threshold) * (1 - 1 / ratio)
```

Here `level` and `threshold` are in dB, and `ratio` is the compression ratio, so `1 - 1/ratio` is the share of the overshoot we remove. `target_reduction` is how much we want to turn this frame down, also in dB.

Then, instead of jumping straight to it, we move only a fraction of the way there each frame. Attack is how quickly we move when we need more compression, release is how quickly we let go when we need less.

```
attack_coeff  = exp(-1 / (attack_time_in_samples))
release_coeff = exp(-1 / (release_time_in_samples))

if target_reduction > current_reduction:
    current_reduction = attack_coeff  * current_reduction + (1 - attack_coeff)  * target_reduction
else:
    current_reduction = release_coeff * current_reduction + (1 - release_coeff) * target_reduction
```

`current_reduction` is the smoothed amount we're currently reducing by, in dB.

A short attack means the gain reduction catches up quickly, and a long release means it eases back slowly, which is exactly what keeps the compression from sounding abrupt.

Now, if we see the graph, it's like a straight line on the compression level; to make this transition even better at the corners, we use a knee.

<img src="/images/blog/building-audio-compressor/knee-curve.png" alt="Hard knee vs soft knee" class="post-image-small" loading="lazy" />

Instead of a sharp corner exactly at the threshold, the knee bends the line over a small range around it. So the compression comes in gently, reaches the full ratio after the knee, and the curve looks smooth instead of kinked. If `x` is how far the input is above the threshold (in dB), `W` is the knee width, and `y` is the output level relative to the threshold, then:

- `x < -W/2` → no compression, the signal passes through unchanged.
- `-W/2 <= x <= W/2` → a quadratic blend:
  `y = x + (1 / ratio - 1) * (x + W/2)^2 / (2 * W)`
- `x > W/2` → full ratio:
  `y = x / ratio`

With `W = 0` this reduces back to a hard knee.

Once all of this is done, the last step is to apply the smoothed reduction to the original signal. Since we mostly turned the loud parts down, the whole thing ends up quieter, so we add back the makeup gain to bring the level up again.

---

We also added an option to feed a second sound signal into the compressor on which the peak detection is done, while the compression is still applied to the first (main) signal. In other words, the compressor can listen to one track but act on another. For instance, keep the music on the main track and a voice-over on the second, and the music will drop in volume every time the voice comes in. This is called `ducking`. You can also put a filter before the detector so it only reacts to certain frequencies, or add a small delay to the main sound so the compressor starts working just before the loud part actually plays.

## The PRs

Audaspace: [#80](https://github.com/neXyon/audaspace/pull/80), [#81](https://github.com/neXyon/audaspace/pull/81) and [#82](https://github.com/neXyon/audaspace/pull/82)

Blender: [#166373](https://projects.blender.org/blender/blender/pulls/166373)

## References
- https://github.com/p-hlp/CTAGDRC
-  [https://www.researchgate.net/publication/277772168_Digital_Dynamic_Range_Compressor_Design-A_Tutorial_and_Analysis](https://www.researchgate.net/publication/277772168_Digital_Dynamic_Range_Compressor_Design-A_Tutorial_and_Analysis)

Hope people like this feature when it releases in Blender 5.4.

I really learned and enjoyed a ton while working on this!!

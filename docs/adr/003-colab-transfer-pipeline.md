# ADR-003: Pipelined Colab Transfers in One GPU Session

## Context

Series colorization previously uploaded, colorized, and downloaded each volume in sequence. The GPU sat idle during network transfers. Shared remote filenames also prevented safe overlap.

## Decision

Submit selected volumes as one batch before the worker starts. Give each volume unique remote input and output paths. Use a bounded transfer pool to upload the next volume during GPU colorization and download a finished output directly while the next GPU job runs. Keep GPU colorization serialized and reuse one session for consecutive jobs with compatible GPU policies. Upload chunking is available for large or unreliable inputs. Wait for transfers before closing or changing sessions.

## Trade-offs

Concurrent transfers use more network bandwidth and remote disk space. The worker and cancellation paths are more complex. The GPU still runs one colorization job at a time to avoid model memory contention; this pipeline removes transfer stalls rather than promising simultaneous GPU inference.

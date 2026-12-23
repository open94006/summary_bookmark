Debugging container OOM kills (exit code 137)

Exit code 137 means 128 + 9: the process was killed with SIGKILL. When the kernel's out-of-memory killer is responsible, docker inspect --format '{{.State.OOMKilled}}' <container> prints true. In Kubernetes the same event shows up in kubectl describe pod as Last State: Terminated with Reason: OOMKilled. An exit code of 143 is different: 128 + 15 means SIGTERM, which is the normal graceful shutdown signal.

docker stop first sends SIGTERM, waits for a grace period of 10 seconds, and then sends SIGKILL. You can change the wait with docker stop -t 30 or with --stop-timeout when the container is created. Kubernetes behaves the same way with terminationGracePeriodSeconds, which defaults to 30 seconds. If your app ignores SIGTERM, every deploy ends with a hard kill and in-flight requests are dropped.

Memory limits are set with docker run --memory=512m. Setting --memory-swap to the same value as --memory, for example --memory=512m --memory-swap=512m, disables swap for the container so it is killed instead of slowly thrashing. Without any --memory flag a container may use all of the host's memory, and one runaway process can push the whole machine into trouble.

On hosts that use cgroup v2 the hard limit lives in memory.max; you can read it from inside the container with cat /sys/fs/cgroup/memory.max. memory.high is a softer threshold: above it the kernel throttles the cgroup and reclaims memory aggressively before anything is killed. The memory.events file contains an oom_kill counter, which is the quickest way to confirm that a kill really happened inside that cgroup.

Language runtimes need to be told about the limit. Old JVMs before 8u191 read the host's total memory and sized the heap far too large; modern JVMs are container-aware and you can use -XX:MaxRAMPercentage=75.0 to keep the heap at three quarters of the limit. For Node.js, set --max-old-space-size explicitly in MiB, comfortably below the container limit, because buffers and native memory live outside the V8 heap. File page cache is also charged to the cgroup, but the kernel can usually reclaim it before killing anything.

Useful diagnostics: docker stats --no-stream shows a one-off snapshot of memory use per container, dmesg | grep -i "killed process" on the host shows what the OOM killer chose, and kubectl top pod reports live usage. In Kubernetes, requests decide scheduling while limits decide when a pod is killed. Pods fall into the QoS classes Guaranteed, Burstable and BestEffort, and under node memory pressure BestEffort pods are evicted first.

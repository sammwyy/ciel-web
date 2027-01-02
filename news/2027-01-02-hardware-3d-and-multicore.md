---
title: Hardware 3D acceleration and parallel multicore Ring-3 scheduling
date: 2027-01-02 12:00
label: Development
link: hardware.html#video
---
Development builds on main add hardware 3D acceleration for QEMU (**VirGL 3D** on `virtio-vga-gl`), VMware and VirtualBox (**SVGA3D** on both `VMSVGA` and `VBoxSVGA`) through `libgl.so.1`, with automatic CPU fallback whenever hardware 3D is unavailable. **Start &gt; Demos** ships Hello Triangle, Hello Cube, Shader Toy, Fractals and Nyancat 3D, and **Task Manager &gt; Graphics** reports real-time GPU engine and 3D utilization alongside draws/s and triangles/s.

The process scheduler now runs ring-3 applications in parallel across all online [SMP cores](hardware.html#cpu) using per-CPU GDT/TSS/FPU state, per-AP one-shot LAPIC preemption timers, soft affinity and work stealing, while keeping a zero-overhead fast path on single-core 8 MiB PCs. Try `make run` for a classic constrained PC or `make runhigh` for 4 GiB RAM, all host cores and VirGL 3D in [QEMU](hardware.html#launcher).

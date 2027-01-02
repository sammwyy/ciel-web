---
title: Ring-3 desktop server, antialiased fonts and workspace polish
date: 2027-01-02 09:00
label: Development
link: desktop.html#apps
---
Development builds on main move the desktop compositor and window manager out of the kernel into a standalone ring-3 server (`/system/bin/desktop.elf`) managed by a declarative service supervisor. Process descriptor limits and concurrent GUI client slots now scale dynamically with RAM while keeping the 8 MiB desktop intact.

The desktop adds 4-bit antialiased TrueType text rendering (`libfont.so.1`) and **Font Manager**, decoupled Light and Dark modes across eight themes, virtual workspaces, a three-zone configurable taskbar with pinned apps and auto-hide, tabbed **Files** and **Terminal**, Trash, clipboard and notification history, and custom CA certificate, proxy and DNS controls in Settings.

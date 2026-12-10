# Multi-Level Cache Hierarchy Simulator

An interactive desktop application for exploring CPU cache memory and memory access performance. Developed using Python and PySide6 for a Computer Architecture internal assessment.

## Features

- Configurable L1, L2 and L3 caches and main memory latency
- LRU, FIFO and Random replacement policies
- Write-back, write-through and allocation policies
- Sequential, random, strided and custom memory workloads
- Animated cache hierarchy and step-by-step guided scenarios
- Hit/miss statistics, average memory access time and performance graphs
- Compulsory, capacity and conflict miss analysis
- Cache contents inspection, access traces and CSV export
- Parameter sweeps and multiple colour themes

## Architecture

```mermaid
flowchart LR
    CPU --> L1 --> L2 --> L3 --> RAM
```

Requests are checked at each enabled cache level until a hit occurs or main memory is reached. The simulator tracks lookup latency and cache statistics.

## Getting started

Install Python 3, then open a terminal in the project folder:

```bash
python -m pip install -r requirements.txt
python cache_simulator.py
```

Select a workload and cache configuration, then click **Run simulation**. Use the Step-by-Step tab to explore individual memory requests.

## Windows desktop application

On Windows, with Python and internet access available, double-click `Build_Application.bat`. The script installs the build dependencies in a virtual environment and uses PyInstaller to generate `dist/CacheSimulator.exe`. It also attempts to create a desktop shortcut. The executable is not included in this repository.

## Project files

| File | Purpose |
| --- | --- |
| `cache_simulator.py` | Simulation engine and PySide6 interface |
| `requirements.txt` | Runtime dependency |
| `Build_Application.bat` | Windows executable build script |
| `cache.ico` | Application icon |
| `Cache_Simulator_Submission_Report.pdf` | Academic technical report |

## Scope

This is an educational software simulation, not a measurement of physical CPU cache performance. Its latency model focuses on demand lookups; write-back traffic is tracked separately. Windows executable builds should be tested on the target machine.

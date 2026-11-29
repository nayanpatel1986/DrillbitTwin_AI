# DrillBit Twin Rig Analytics - application guide

## Opening Rig Analytics
Open http://127.0.0.1:8081/analytics on the application PC. The pages are Overview, Performance, Wellbore, Drillstring, Rig Performance, Predictive, Health, Reports and Configure. The period selector (15 min to 24 h, or a custom range of up to 31 days) applies to every page except Rig Performance, which uses Today, Shift and Last 24 h windows in the rig time zone.

## Demo mode and real data
The mode selector in the page header switches between Demo (simulated sample well) and Real data. Demo mode shows a red DEMO MODE - SIMULATED DATA banner, uses its own records and configuration, and is never switched on or off automatically. Results in demo mode are not field validation. Real mode reads the historian (TimescaleDB) filled by the PLC collector. Historical real data is viewed by choosing a custom period.

## Data status pill
The pill in the header explains whether a page has data: Live, Historical, Demo, PLC disconnected (collector reports Modbus errors), Stale (no sample for more than 60 s), Not mapped (no Modbus mapping for the tag), No data in period, Insufficient history (fewer than 30 samples), or Database unavailable. Click the pill to see the status of each signal. A value of zero from a mapped, fresh signal is a valid zero; a missing value is shown as blank, never as zero.

## Evidence (traceability) button
Each page has an Evidence button that lists the source tags, rig, well, section and bit run, the period and time zone, the calculation method and version, the configuration revision and approved benchmarks used, data coverage, excluded events and known limitations.

## Overview
Parameter strip, current rig state and time in state, the Drilling Intelligence Index (count of indicators within approved limits - not a probability), and a last-2-hours ribbon with ILT and connection and trip efficiency against approved benchmarks.

## Performance (Drilling Performance)
Subpages Overview, Optimization, Bit Performance and Drilling Dysfunction. Validated footage, on-bottom ROP (footage while drilling divided by drilling time) and interval ROP (footage divided by elapsed time), ROP versus depth, comparable sections and bit runs. MSE and depth of cut are only shown when WOB and RPM units are confirmed and the torque unit is set. Parameter relationships are associations, not causes.

## Wellbore (Wellbore Intelligence)
Subpages Overview, Well Balance, Hole Cleaning, Hydraulics and Wellbore Risk. ECD and well balance need mud weight and rheology (mud check record), the well programme with pore pressure and fracture gradient, casing and the drill string. Hydraulics needs pump liner and stroke, efficiency, surface lines and bit nozzles.

## Drillstring
Subpages Connection, Trip, Torque & Drag, BHA / Drillstring and String Speed. The Connection log lists every connection with start time, depth, duration, phases (pre-connection, slips-to-slips, post-connection), time above the approved target, hook load / bit depth / flow / standpipe pressure traces, and excluded or incomplete events with the reason. The Trip subpage shows trip in and trip out speed, moving time, stand connection time, circulating and reaming time and the trip sheet (expected versus actual hole fill).

## Rig Performance
Today, Shift, Connections, Trips and ILT / NPT. ILT (invisible lost time) is time above the approved benchmark; it is an estimate and not a saving. Shift windows come from the rig profile shift start times.

## Predictive
Risk forecast, optimization, offset comparison and anomaly detection. Indicators are rule-based against approved limits and equipment ratings; no probabilities or remaining life are invented.

## Health (Analytics Health)
Data confidence, analytics accuracy, sensor health and model performance: per-tag coverage, staleness, gaps, flat lines and spikes, and cross-checks such as sensor ROP versus footage-based ROP.

## Reports
Predefined reports (connections CSV, trips, drilling, management evidence report) and custom reports, data explorer, trend analysis, parameter correlation, statistics and raw data viewer. The management evidence report covers data coverage and validation, connection, drilling and trip performance against approved targets, excess-time opportunities with written assumptions (estimates, not savings), before/after comparison only between comparable periods, deployment requirements and limitations.

## Configure
Subtabs Data source, Rig profile, Thresholds, Well programme, Well management, Records, Offset wells and Requirements.
- Data source: mode selector, Modbus mapping status, sensor unit verification, Ask DrillBit Twin local model settings and approved documents.
- Rig profile: rig name, time zone, shift start times, equipment.
- Thresholds: state detection thresholds, connection target, trip rate targets, trip sheet and flowback settings, survey settings, torque unit and limits. Saved as a new revision per rig; past periods use the revision in force then.
- Well programme: section table imported from CSV or entered; activation requires review.
- Well management: casing, wellbore, rig equipment, approved benchmarks.
- Records: mud checks, bit/BHA runs, surveys, events and NPT, benchmarks. Each record has an effective date and time; corrections keep history.
- Requirements: what to enter for each feature, units and the exact place to enter it, and readiness by feature.

## Ask DrillBit Twin
The chat button at the bottom right opens the assistant. It answers questions about trends, statistics, comparisons, activity durations, connections, trips, events, benchmark adherence, missing configuration, application features and approved local documents. All numbers are calculated by the analytics backend from the selected source; the local model only interprets the question and words the answer. It cannot change settings, write to the PLC or run commands. When the local model is not running, the assistant works in limited mode with built-in question handling.

## Safety and read-only operation
Rig Analytics never writes set points or commands to the PLC or rig equipment. Engineering limits come only from approved configuration, the well programme or equipment ratings that you enter.

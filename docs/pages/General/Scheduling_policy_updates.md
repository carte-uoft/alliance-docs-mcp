---
title: "Scheduling policy updates/en"
url: "https://docs.alliancecan.ca/wiki/Scheduling_policy_updates/en"
category: "General"
last_modified: "2026-12-16T21:48:01Z"
page_id: 32978
display_title: "Scheduling policy updates"
---

This page records changes to job scheduling policies
which might affect the behaviour of job submission commands sbatch, salloc and  srun.

== RAPs and compute accounts ==

=== RAC RAPs (allocations) ===

* RAC 2026 RAPs activated
** Fir: 2026-04-06
** Nibi: 2026-04-06
** Narval: 2026-04-07
** Rorqual: 2026-04-07

=== Default RAPs ===

* New definition of an active default RAP: a def-*_(cpu|gpu) compute account is considered active if it has been used with at least one pending or running job in the last 7 or 14 days (depending on the cluster).
** Implementation date and time window:
*** Fir: 2026-09-03, 14 days
*** Nibi: 2026-09-03, 14 days
*** Narval: 2026-10-30, 7 days
*** Rorqual: 2026-10-14, 7 days
** Before the change, the time window was about 10 minutes long. In fact, a default RAP became inactive as soon as there was no job in the output of squeue. That definition kept the number of active default RAPs relatively low.
** After the change, the number of active default RAPs has increased.
** Consequently, the allocated amount of RawShares is now reduced for each default RAP because the total amount of RawShares reserved for all default RAPs is divided equally among the active ones.
*** Note 1: the division is done independently for CPU and GPU RAPs.
*** Note 2: in parallel of this change, the demand for GPU resources has increased significantly. There are really more users that want to submit jobs to a fixed amount of resources, which has lengthened even further the waiting time.
** Reasons for this change:
*** With a certain rotation of newly active and inactive default RAPs, having respectively a very high and a low priority, the average priority of the active default RAPs was too high, and this was affecting the RAC RAPs that were used continuously but not at their full potential.
*** At the beginning of summer 2026, our investigations have found an increasing amount of RawUsage from the inactive default RAPs, and this result was caused by the increased rotation of active and inactive default RAPs. To ensure the intended fairness in the system between default and RAC RAPs, we had to adjust the implemented scheduling policy.

=== Sub-allocations ===

* Sub-allocations available
** Fir: 2026-04-06
** Nibi: 2026-04-06
** Narval: 2026-04-07
** Rorqual: 2026-04-07

== CPU jobs ==

(none as of May 1, 2026)

== GPU jobs ==

* All GPU requests must specify a GPU model or an instance model
** Fir: 2026-04-06
** Nibi: 2026-04-06
** Narval: (coming soon)
** Rorqual: 2026-04-17
* Only one MIG instance may be requested at a time
** Fir: 2026-04-06
** Nibi: 2026-04-06
** Narval: (coming soon)
** Rorqual: 2026-04-17
---
title: "SubatomicPhysics/Experiment Workflows"
url: "https://docs.alliancecan.ca/wiki/SubatomicPhysics/Experiment_Workflows"
category: "General"
last_modified: "2026-11-25T04:27:14Z"
page_id: 35193
display_title: "SubatomicPhysics/Experiment Workflows"
---

< SubatomicPhysics
__TOC__

= ATLAS =

ATLAS researchers using Alliance resources as a Tier-3 facility or for local analysis should follow the official ATLAS Canada setup instructions rather than building custom environments from scratch.  These documents are hosted at CERN:

* ATLAS Canada Tier-3 Documentation
* ATLAS Software Documentation
** ATLAS Container Guide
** Basic Account setups (grid certificates and Tier-3 user configurations)
** ATLASLocalRootBase setup
** Tier3 requirements / installation instructions
* ATLAS Docs Search (requires CERN login)

= Belle II =

Belle II software (basf2) and externals are distributed via CVMFS under /cvmfs/belle.cern.ch/.
* Use an Apptainer container matching the target Enterprise Linux version required by your basf2 release.
* Bind /cvmfs, /project, and /scratch when launching your container, then initialize the Belle II environment using the standard b2setup scripts.

= SNOLAB and Underground Experiments =

Experiments based at SNOLAB (such as SNO+, DEAP-3600, PICO, SuperCDMS, nEXO, and NEWS-G) commonly rely on experiment-specific builds of ROOT, Geant4, and custom simulation frameworks (such as RAT):

* Containerized Builds: Package experiment software stacks inside Apptainer .sif images stored in /project so all team members share a reproducible environment across clusters.
* CVMFS Access: Check whether your collaboration maintains a dedicated CVMFS repository (e.g., under oasis.opensciencegrid.org or computecanada.ca) and contact the SPNT if it needs to be mounted on a specific cluster.

= T2K, Hyper-Kamiokande, and TRIUMF Experiments =

* CVMFS & Containers: Neutrino and nuclear physics frameworks (including ND280 software, WCSim, and Geant4-based detector simulations) run cleanly inside EL8/EL9 Apptainer containers with /cvmfs mounted.
* GPU Acceleration: Photon-tracking simulations (such as Chroma or GPU-accelerated Geant4/Opticks workflows) can leverage GPU nodes on Narval, Fir, Nibi, Rorqual, or PAICE clusters (Killarney, tamIA, Vulcan) using Apptainer's --nv flag.

= Adding Your Experiment =

If you are a member of a Canadian subatomic physics group and would like to document recommended setup steps for your collaboration here, please edit this page or submit a ticket with [SPNT] in the subject line.
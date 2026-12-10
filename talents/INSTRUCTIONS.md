# How to Run Talents
## Staged talent sims

The staged workflow generates its own candidates and replaces the old
`suite.py --talents` workflow. It does not use TTM files.
Review the realm-specific search configuration and stage settings before a run.

From the repository root, run the full staged panel and confirmation:

```powershell
python suite.py --talents --ptr --reference-simc B:\simc\bin\x64\Release\simc.exe
```

Omit `--ptr` for live. `SIMC_PATH`, a `reference_simc` string in the ignored
`local_secrets.py`, or a `simc` executable on PATH can supply the reference
instead of `--reference-simc`. For example:

```python
reference_simc = r"B:\simc\bin\x64\Release\simc.exe"
```

Precedence is the command-line option, `SIMC_PATH`, `local_secrets.py`, then
PATH. The reference must match the selected
realm's talent metadata. The suite uses the custom APL and Raidbots, and
requires the complete raid and dungeon panel. The previous `--local`,
`--auto_download`, `--dungeons`, `--composite`, `--trinkets`, and `--exclude`
filters do not apply to this workflow and are rejected.

The shared custom APL comes from PTR Raidbots report
[jX8qKH6a72fFrCAbzPodez](https://mimiron.raidbots.com/simbot/report/jX8qKH6a72fFrCAbzPodez)
(SimC revision `98b7c5e0d0598af4299c36b9dca1d89b25095914`). Recheck it
when the tree or SimC changes. An APL change invalidates the input fingerprint
of earlier runs: do not resume or combine those jobs with the new APL.

Add `--talent-plan` to see the job plan without submitting. The default run
directories are `talents/runs/suite-live` and `talents/runs/suite-ptr`; repeat
the same command to resume. `--fresh` chooses a new timestamped directory
without deleting earlier results. Alternatively, `--talent-run-dir PATH` selects
an explicit run directory for starting or resuming; with `--fresh` it must not
already exist. The confirmation directory is the run directory with `-confirm`
appended. After successful confirmation, the suite automatically publishes
verified charts to `talents/results/`, replacing the corresponding existing
files for either realm, then applies verified recommendations to `config.yml`.
Use `--talent-no-apply` to publish without changing the config, or
`--talent-no-publish` to skip both publication and config updates for review.
`--talent-plan` does neither. If publication fails, the suite stops before
applying. If application fails, charts may already be published; correct the
error and resume the same run without `--fresh` using `--talent-run-dir PATH`.
Once a config update succeeds, its changed fingerprint prevents resuming that
run or publishing its charts again; start a fresh run for new results.
If staged pipeline code changes while a run is stopped, review those changes
and add `--talent-accept-code-changes` when resuming the same directory.

Live and PTR have different trees: live uses `talents/search-live.yml` without
the PTR-only seeds or Consistent Form choice. PTR uses `talents/search.yml`
and the reviewed PTR overlay. Current `config.yml` gear and the custom APL
are PTR-oriented, so configure and validate live-appropriate gear, class
talents and APL before using live. Before submitting live jobs, a short local
SimC preflight checks representative builds with the configured gear and APL;
it stops on errors and leaves a log in the run directory. This is not a
substitute for validating live gear or fight assumptions. Do not change
configuration during an active run.

From the repository root, plan a PTR run with a local SimC executable:

```powershell
python talents\staged.py --run-dir talents\runs\example --ptr --overlay talents\ptr-overlay.yml --simc B:\simc\bin\x64\Release\simc.exe
```

Add `--execute` to generate the catalog and run the jobs. Alternatively, use
`--raidbots --reference-simc PATH` instead of `--simc PATH` and set
`RAIDBOTS_API_KEY` or configure `api_secrets.py`. PTR talent data and the
configured Raidbots API both use `mimiron.raidbots.com`. A plan prints the
maximum builds and job counts; it does not
submit jobs or write a catalog. A local `--data PATH` can supply a saved
Raidbots talent JSON instead of downloading it. The data must match the SimC
realm and patch: `--ptr` selects PTR SimC, while without it the live realm is
used. Before execution, the runner compares snapshot entry names, node IDs,
maximum ranks, spell IDs, definitions, selection indices, point thresholds,
subtrees, and tree types against the local executable. It also checks for
additional Shadow talents missing from the snapshot. It
stops on mismatches. For Raidbots, the reference executable is a comparison
point, not proof that Raidbots is running the same SimC revision. This check
does not validate graph links, all game conditions, spell coefficients,
or whether the snapshot and SimC agree on build legality.
The runner probes the reference for an embedded Git revision and compares it
with each distinct Raidbots revision after results arrive. It warns if they
differ, or if the reference has no embedded revision; different revisions do
not prove the reference is older or that talent data changed. A reference
without Git metadata cannot be compared automatically. The comparison also
runs on resumed jobs and in standalone confirmation.

For Raidbots add `--stages talents\raidbots-stages.yml`. Raidbots rejected
1,000 iterations and `target_error=0`; its tested stage configuration starts
at 5,000 iterations and uses the Raidbots default target error. Import-string
jobs also use 5,000 iterations rather than the local backend's single
iteration. This increases the projected work and cost substantially; review
the plan before submitting. Local SimC retains the original settings.

If you deliberately accept a mismatch after reviewing it, pass
`--allow-unverified-talent-data`; the warning and risk remain. Do not use this
to treat the generated catalog as verified.

The explicit `--overlay talents\ptr-overlay.yml` corrects three known stale
fields in the Mimiron snapshot using PTR client build 12.2.0.71269: Swarm of
Tentacles, the hero Halo spell ID, and the Perfected Form/Consistent Form
choice. It checks the expected old or new values, prints each change and
refuses unexpected values. The unmodified snapshot and overlay hashes are
recorded in the catalog. This is a reviewed correction, not an extracted
complete client tree: the 120 existing nodes and 180 links between those nodes
were compared to the base client data, but all conditions, hotfixes and build
legality have not been independently verified. Recheck after a PTR update.
Omit the overlay once the upstream tree is current, or when using unrelated
game data. Old catalogs without the current metadata schema must be regenerated.

By default, the first stage starts with at most 30,000 builds at 1,000
iterations, then promotes up to 3,000 builds at 5,000 iterations, and finally
up to 300 builds at 20,000 iterations. All stages cover the configured
weighted raid fights and DungeonSlice. These are starting settings, not
validated thresholds or a guarantee of the best build. Review the printed job
count and expected cost before adding `--execute`.

The runner stores its catalog, inputs fingerprint, jobs, intermediate scores,
promotion lists and final import strings in the run directory. Repeating the
same command resumes completed jobs. Changed inputs or a changed local SimC
binary require a new run directory. Raidbots `latest` often moves during a long
run, so a changed revision is recorded per result in `simc_revisions.json` and
the run continues, with a warning at the end if results span revisions (add
`--strict-revision` to stop instead). If you edit pipeline code mid-run, resuming
asks you to rerun with `--accept-code-changes`, which refreshes only the
manifest's code hashes and keeps `manifest.json.bak`. Dropped Raidbots
connections are retried automatically. For a fast patch-day check use
`--search talents\quick-search.yml --stages talents\quick-raidbots-stages.yml`
(2,000 builds, two stages). For the full 30,000-build search use
`--stages talents\panel-raidbots-stages.yml`: the first stage screens every
build on a three-scenario panel (`pw_na_1`, `pw_na_8`, `slice`) set by a stage's
`scenarios` list, ranking each scenario separately, then only survivors get the
full 20-scenario scoring (about 85 jobs rather than 360). The panel now
promotes 2,000 rather than 3,300; replaying the completed TC run retained all
300 finalists, but this in-sample check is not a guarantee on future data. On the earlier
screening data this panel kept the top 1% of every context, but that was tested
on the same data it was chosen from. `--reuse-jobs-from OLD_RUN` copies completed
jobs whose inputs and iteration counts are identical, so a new run can start
from an earlier one (for example `--catalog OLD_RUN\catalog.json`). Keep the talent JSON snapshot if using `--data`. The
run directory is not published to the website and does not overwrite
published talent results.

`talents/search.yml` reserves separate exploration budgets for each hero tree.
Tentacle Slam and Screams of the Void are retained in the main pool but can be
omitted in exploration; Screams can also be partially ranked. The other listed
provisional locks can likewise be relaxed. The configured `seed_builds`
include the 17 spec/hero allocations from Raidbots report
`eNMZythNevZaPbNiu6Sriy`. Each seed and its
valid configured paired-choice variants count against its hero and pool
budget. A seed must pass the current talent graph, hero, remaining hard-lock,
dependency, and excluded-rank checks; otherwise generation stops. Each original
seed is labeled in the catalog with `seed_names`. Seeds are not guaranteed
promotion: they are screened and promoted like other builds. They reproduce
the report's spec and hero allocations, not its class talents, gear, APL, or
fight settings. Recheck or update seeds when the talent tree changes.
The `exploration_strata` reserve additional samples within the exploration
budget. The Archon stratum takes Thought Harvester and Haunting Shadows without
Tentacle Slam, exploring the broader family suggested by the TC builds. The
Voidweaver stratum also reserves no-Slam builds. Stratum budgets count whole
configured paired variants, are exclusive of seeds, and fail if they cannot be
filled; they are not a guarantee of nearby one-point variants.

Each stage writes `results/Results_*.csv`, `scores.json`,
`context_rankings.csv`, `choice_comparisons.csv`, and `talent_observations.csv`.
Context rankings show the top candidates separately for each hero and fight
category, with their gap from that hero's leader. Use the candidate ID to look
up the final import string; do not treat an overall composite winner as the
winner for every encounter. The choice file
compares otherwise identical configured spec and hero choice pairs, grouped by
fight and hero. Its mean
percentage is descriptive, not a significance test or proof of causation;
selection and simulation noise can bias it. The observations file shows how
often each talent appears in the top 20 and in the whole sampled group; it is
a starting point for investigating potential locks or blocks, not an
automatic recommendation or a controlled test. `finalists.json` and
`talent_strings.json` contain the final candidates and their SimC-generated
import strings.

On completion, `recommended-builds.yml` contains one highest-DPS finalist per
hero for each existing `config.yml` context: Composite, Single, 2T, council,
8T, and DungeonSlice. Different contexts can choose different builds. These
are **unconfirmed** rank-based candidates for review, not uncertainty-aware conclusions; the
extra dungeon contexts remain visible in `context_rankings.csv` but the
current config schema has only one `dungeons` slot.
Names include a hero-choice prefix and the complete stable candidate ID,
followed by selected idol and choice tags plus `ApexN`. The ID links the build
to the catalog and reports. Profiles use the hero talents in each import string.

Before applying recommendations, compare them and their runners-up with the
current configured builds on a consistent revision:

```powershell
python talents\confirm_builds.py --source-run talents\runs\example --run-dir talents\runs\example-confirm --reference-simc B:\simc\bin\x64\Release\simc.exe
```

Add `--execute` to submit. By default this selects the top three finalists per
hero and context, plus all current configured builds; `--top` changes that
number of finalists. Current builds bypass screening and promotion: all are
protected by inclusion in every confirmation scenario, but are not part of the
earlier stages. It uses 50,000 maximum iterations per scenario and 100,000 for the
two 8-target scenarios and DungeonSlice. Raidbots's default target error can
stop profiles sooner. The tool uses the source run's base, APL, gear and
scenario settings, verifies their hashes, and stops if Raidbots changes
revision. All imported builds must match the fixed class tree in the base
profile; a local SimC reference checks this before submitting any jobs.
Results are in `scores.json` and `results/`, with raw error bars in `jobs/`.
The confirmation's `recommended-builds.yml` ranks both current builds and
selected finalists using the confirmed results, independently by hero and
context; winning current builds retain their configured names. These are
still point-estimate rankings, not a significance test.
The standalone confirmation command never updates `config.yml` automatically.
Resume using the
same command after a connection failure. If revisions change, use a fresh run
directory rather than mixing results.

The confirmation also writes CSV, JSON, and Markdown charts to its `charts/`
directory, with a `talent-strings.json` name-to-import mapping. Chart JSON uses
the legacy `talents-top` data shape. Current-build labels include their baseline
IDs to distinguish duplicate configured names. Chart percentage differences
are relative to the overall chart leader, not the legacy Base actor. They are
point estimates across the confirmation candidates, not significance tests.
The suite publishes these charts and then applies the recommendations unless
disabled as described above. Direct `staged.py` and `confirm_builds.py` runs
do not publish or apply them.
For manual review or publication **before** applying config changes:

```powershell
python talents\publish_reports.py --source-run talents\runs\example --confirmation talents\runs\example-confirm --reference-simc B:\simc\bin\x64\Release\simc.exe
```

Add `--publish` after review to replace the corresponding files in
`talents/results/`. The command recomputes from verified confirmation jobs
instead of trusting edited chart files. It does not remove other historical
reports; check for stale contexts if the configured council target count
changes. Both publication and applying recommendations require the config
used by the run, so publish first if you intend to do both.

For a complete staged Raidbots run followed automatically by confirmation,
add `--confirm` to `staged.py` with `--apl --raidbots --reference-simc PATH`
and add `--ptr` for PTR.
It creates a sibling run directory with `-confirm` appended. This mode requires
verified talent data, a `final` stage, the catalog in the run directory and no
extra dungeon scenarios. The staged run may span revisions, but the
confirmation requires one revision; it cannot recover builds lost to earlier
screening or revision drift. An already completed confirmation can regenerate
its recommendations with the confirmation command and `--recommend-only`.

Preview confirmed changes against the exact config used for the run:

```powershell
python talents\apply_builds.py --run-dir talents\runs\example --confirmation talents\runs\example-confirm --reference-simc B:\simc\bin\x64\Release\simc.exe
```

After review, add `--apply` to update only the talent names and strings in
`config.yml`, preserving its other fields and comments. The command refuses to
update if the config has changed since the run, if an expected field is
missing, if confirmation inputs or raw jobs no longer match, or if required
results are missing. Applying unconfirmed stage-only recommendations requires
the explicit `--allow-unconfirmed` override; these do not protect current
builds. For an unconfirmed preview with a non-default final stage name, supply
`--final-stage NAME`. Publishing is never automatic.

Promotion balances the number of selected builds between hero groups while
round-robining fight categories, keeping paired spec and hero choices together
when both were generated. Whole paired units and small promotion limits can
prevent exact balance or coverage of every category. It does not yet use
simulation error bars, protect manual comparison builds during promotion, or automatically
change talent rules. Unconfigured choices are sampled without paired
counterparts. A build may be eliminated early by noisy results; inspect
the results and adjust constraints, budgets, or iteration counts for another
run.

The built-in categories are raid Composite, Single, 2T, council and 8T, plus
one DungeonSlice. DungeonSlice is a generic synthetic fight; it is not separate
validation for low and high keys, a specific dungeon, or a particular pull
route. The current raid weights and gear are provisional and not season 3
encounter models. Fight weights are normalized within each category before
calculating weighted DPS.

To compare additional dungeon or key-level models, add explicitly validated
SimC settings to a copy of the stage YAML. Each entry creates an additional
independently ranked and promoted fight category and adds a job for every batch:

```yaml
dungeon_scenarios:
  LowKeys: |
    # Replace with a validated low-key simulation setup.
    fight_style=DungeonSlice
  PushKeys: |
    # Replace with a validated push-key route or setup.
    fight_style=DungeonSlice
```

These illustrative placeholders are identical, not validated key-level
models. Supply distinct tested settings for meaningful comparisons. Utility,
survivability, group composition and kill times are not captured by a
damage-only ranking.

### Configure the search

Edit `talents/search.yml` to specify separate Archon (`AR`) and Voidweaver
(`VW`) hypotheses. Under `spec` and `hero`, map a talent name (or numeric
entry ID) to an exact rank, or to `[minimum, maximum]`. Unlisted entries are
optional. A requirement of `0` excludes a talent. Names are case-insensitive;
use an entry ID when a name is ambiguous.

For example:

```yaml
hero_subtrees:
  AR:
    subtree_id: 19
    spec:
      psychic_link: 1
      tormented_spirits: [0, 1]
    hero: {}
    dependencies: []
```

Dependencies mean that if the first entry is selected, all entries in `then`
must also be selected. They may refer to either tree using `spec:` or `hero:`.
The reported count is an upper bound when dependencies are configured.

From the repository root, inspect the search without generating or running sims:

```bash
python talents/generate.py --ptr --overlay talents/ptr-overlay.yml --verify-simc path/to/simc
```

To use a saved Raidbots talent JSON snapshot and generate a catalog:

```bash
python talents/generate.py --data path/to/talents.json --output path/to/catalog.json
```

The default locks are provisional. The main pool adds Mental Decay, Shattered
Psyche, and Shadeburst for Archon, and Shadowy Insight and Shadeburst for
Voidweaver, based on old top-build reports. The reports reflect an older patch
and a previously constrained search. Idol and choice-node
exclusions are deliberately not inferred from the old exports because some
choices were fixed before generation. Old exports contain removed talents;
recheck the locks when the tree changes.

The configured budget is divided between the hero groups. Each group reserves
`exploration_percent` of its budget for builds violating at least one of its
`exploration_relax` spec locks. The remaining builds obey all configured
locks. A hero can set an `exploration_budget` overriding its percentage to
fit complete paired units. At the defaults, Archon has 13,504 main and 1,496
exploration builds; Voidweaver has 13,500 and 1,500 respectively. Only the
listed locks are relaxed; every other constraint still applies.
When lowering the total budget for a test run, also lower or remove Archon's
absolute `exploration_budget`; it must be smaller than that hero's allocation.
Promotion is based on scores, so exploration builds are not guaranteed to
survive subsequent stages.

Each group samples distinct spec/hero combinations with a fixed seed. For a
selected configured paired spec or hero choice, the generator includes the
other legal choice when it satisfies the pool rules and dependencies. The
defaults pair Mind's Eye/Distorted Reality, Misery/Invoked Nightmare, Archon's
Energy Compression/Sustained Potency and Perfected Form/Consistent Form,
and Voidweaver's Void Empowerment/
Darkening Horizon. Multiple paired nodes create all legal cross-combinations,
which consumes the fixed budget faster. Pairing changes the sampling
distribution; it does not guarantee every possible build is covered.
Generation prints the number of distinct allocations after collapsing the
configured paired choices per hero. Review it before changing the pairing
rules: unpaired options are sampled but no longer guaranteed matched tests.
Dependencies are checked after sampling; the generator
fails if it cannot fill the requested budget within `max_attempt_factor`,
unless it exhausts the entire search space. It refuses to overwrite an existing
catalog. The catalog records the generator revision, sampling algorithm and
Python versions, and hashes of the talent data, overlay and search config.
Keep the original data, overlay, config, and repository revision to reproduce it.

The imported generator is vendored at commit
`19f2f3eede6ca25c8e8d1767faa46c2c845e7734`, with its MIT license under
`internal/vendor/simc_talent_generator/`. Verify the talent snapshot against
the SimC build used for a run; a PTR data snapshot can change independently of
SimC.

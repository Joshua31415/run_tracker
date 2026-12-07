# Using the dashboard

The runs table and its sidebar (projects, sweeps), notes, curves, compare, deleting runs and
visualizations (a run's videos and images). The code a run trained with: [Code snapshots](code-snapshots.md).
Rendered visualizations and "Run policy": [Rendering visualizations](rendering.md).

Runs are grouped by project. A project is what rsl_rl calls an experiment (`experiment_name`); the
code and the API keep the name `experiment`.

## Runs table

- The fixed columns are the run's name, source, project, status, tags, iteration, visualizations
  (the number of videos and images of its newest rendered checkpoint) and start time. "Columns ▾" adds config keys and scalars. For a scalar, choose the value its
  column shows: the latest, the max, the min, or the mean of the last 100 logged points
  (`mean100` in the header). The list starts with "Differ between runs": the config keys whose
  values are not the same in all runs of the project selected in the sidebar (of all runs
  when none is).
- The Source column shows only when the runs differ in source, the Project column only when
  they differ in project. "The runs" are those of the sidebar filter and "Show hidden"; the
  search and the status filter do not change the columns.
- The column after Run shows whether you opened the run's page: ● not viewed yet, ○ viewed.
  Opening the run page marks it as viewed; click the dot to change it, or right-click selected
  runs for "Mark as viewed" / "Mark as not viewed". "All | Not viewed | Viewed" above the table
  shows only those runs (`viewed=no|yes` in the URL), each with its count among the runs the
  sidebar and search leave. Stored in `annotations.db` (`run_flags.viewed`), so it is the same in
  every browser and for everyone using this server.
- "What this run tests" on a run's page lists the config keys where the run differs from its
  baseline: its own, else the project baseline (one that is not in the index is skipped).
  Without a baseline, it compares with the most common value of each key among the runs with the
  same project name, from every source; on a tie, the value of the run that started first wins.
- The differences there and on Compare ("Config differences") are shown so they can be read at a
  glance (code: `readable` in `src/tracker/diff.py`, `components/DiffTreeBody.tsx`):
  - Keys are a tree: a shared prefix such as `agent.algorithm` is a heading row of its own, which
    ▾/▸ closes and opens, and each key shows only its last parts; hovering a key shows the whole
    key.
  - A section one side uses and the other does not is a heading saying "Not used" / "Used",
    closed at first. Not used means every key under it is None or missing, such as
    `agent.algorithm.optimality_constraint` in runs where `optimality_ratio` is None.
  - A section only some configs have, such as an observation term switched on in one run and off
    (None) or left out in another, is one row per parent: `env.observations.mode_inference` lists
    `keypoint_pos, root_height` for one side and `base_ang_vel, …, joint_vel` for the other.
    It is closed at first; ▸ opens the keys inside. On Compare, a key the runs that have the section disagree
    on stays a row of its own.
  - Paths whose last 3 parts are the same (one file at a cluster path and at a local path) go into
    a closed "Same file at another path (N)" part at the end.
- Config keys the training code renamed or added. A rename maps an old key to its new name (both
  exact, or both ending in `.*` for every key under a prefix, e.g.
  `agent.algorithm.mode_classifier.*` → `agent.algorithm.mode_reward_model.*`); runs with the old
  key are compared as if it had the new name. An added key's value is what runs without the key
  count as having; it fills the key only in projects where some run has it. Both apply to the run
  diff, Compare, the "Differ between runs" keys, config columns and the pinned keys; the Config
  tab and rendering use the config as it was read. Code: `src/tracker/key_changes.py`.
  - The lab code records them: `[lab] key_changes` in config.toml names a YAML file in the lab
    checkout with the lists `renames` (`{old, new}`) and `added` (`{key, value}`); other sections
    are ignored. The same file in every other git worktree of that checkout is read too,
    uncommitted edits included, so a branch's renames count before it is merged. The files are
    read again at most every 30 s; the page shows a change after a reload. A lab can keep the file
    complete with a pre-commit hook that refuses a commit that drops a config key without an
    entry.
  - "Renamed keys ▾" and "Added keys ▾" show the lab's entries (read-only, with any file that
    could not be read) and hold your own, which win over the lab's for the same key. In the diff,
    a row whose key one side lacks gets "Renamed…" (pick the key it pairs with, or the whole
    section) and "Default…" (prefilled with the known value) on hover; they add to your own
    lists (UI settings `config_key_renames`, `config_key_defaults`).
- The first section of the sidebar is "Projects". Pick a project (or all projects) there: it is the
  scope, and the views, statuses, sweeps and tags below it count only its runs. The dashboard
  opens with none picked and shows no runs until you do; picking a view, a status or searching
  then shows all projects. Switching projects while a sweep, group or "No sweep" is selected
  that has no runs in the new project selects that project's newest sweep instead.
- Projects can be put into groups by hand; groups nest. "+" at the Projects heading makes a
  group; a group's "⋯" has New subgroup…, Rename, Move to… and Delete… (its projects and
  subgroups move up a level), a project's "⋯" moves it into a group. Projects and groups can
  also be dragged onto a group, the heading or the strip at the end (the top level). Clicking a
  group's name picks it as the scope, every project in it and in its subgroups (`?pgroup=<id>`),
  and opens or closes it, as in the Sweeps tree; ▸/▾ only opens or closes it. Its count is the
  runs of the projects below it. Deleting the picked group picks its parent (or all projects).
  Groups are kept in the UI setting `project_groups`.
- "Status" in the sidebar shows only the runs with that status; click several to show runs
  with any of them, click again to turn one off. It combines with the other sidebar filter and
  the search. The search matches the run's name, ID, source, project, status, tags, note, sweep,
  sweep description and description.
- A run's sweep is the name it was submitted with, read from its job by the source's launcher
  (`SourceJobs.sweep`; a launcher whose `sweeps_from_jobs` is false reads none). Runs submitted
  without one are in no sweep; you can give them one by hand (see below). The "Sweep" column
  shows it in the table. A sweep's description is read the same way (`sweep_description`);
  selecting a sweep shows the text of its newest run above the table (a later run's text replaces
  the earlier one) and hovering its sidebar row shows its full name and that text. Under it is
  the sweep's **takeaway**, what the sweep found, in Markdown: a lab tool writes it over the API
  (for example Claude, after it analyzes the sweep; see [Your lab's tools and
  Claude](lab-tools.md)), and "Edit" (or "Add takeaway") changes it here; Save stores it, Cancel
  drops the change.
- "Sweeps" in the sidebar is a tree, like folders and files: groups, which can hold other groups
  and sweeps to any depth, with the sweeps at the bottom. At each level the groups come first
  (by name), then the sweeps, the one with the newest run first. "No sweep" at the end shows the
  runs in no sweep. Click a sweep to show its runs, or a group to show the runs of every sweep
  below it; the box above the table shows the group path (`push-bonus / classifier`). A
  group's count is the runs of all sweeps below it. Within a project, sweeps and groups with no
  runs in it are not listed, except an empty group (so a new one shows).
- Groups hold sweeps, not runs. Each group and each sweep is in one place: one group, or the top
  level. Nothing is filed automatically, and filing never touches a run's files.
- "+" at the Sweeps heading makes a group at the top level. The "⋯" of a group: New subgroup…,
  Rename, Edit description, Move to…, Delete…. Deleting asks first; its subgroups and sweeps move
  up one level and no run is touched. The "⋯" of a sweep: Move to…, Edit description (shown after
  the job-script texts), Rename. Rename works only for a sweep set by hand: a sweep named in a
  job script keeps that name.
- ▸/▾ collapses a group. Clicking a group's name selects it and also opens or closes it. This
  browser remembers which groups are collapsed; the groups around the selected row stay open.
- Select several sweeps and groups as in a file manager: Ctrl (or Cmd) + click adds or removes
  a row (and does not open or close a group), Shift + click selects the shown rows from the row
  last clicked to this one, Ctrl + Shift + click adds that range. The table shows the runs of
  all of them, and the address holds them all.
- Drag a sweep or group by its row onto a group to move it there, or onto the "Sweeps" heading or
  the "Drop here for the top level" strip (shown at the end while dragging) to move it to the
  top level. It does what "Move to…" does. Only places it can go light up: not where it is now,
  and for a group not itself or a group below it. Holding it over a closed group for half a
  second opens the group, and a drop into a closed group opens it. "No sweep" cannot be dragged.
- Dragging a selected row drags the whole selection, in one request that moves all or none (a
  name already taken in the target refuses the move). "No sweep" is left out, and so is anything
  below a selected group, which goes along with it. Dragging a row that is not selected drags only
  that row. With 2 or more movable items selected, "Move to…" in the menu of a selected row
  reads "Move N items to…" and does the same. The selection stays selected.
  For a sweep inside a selected group, dragging it moves the group (the outermost selected item),
  while its own ⋯ "Move to…" moves only that sweep.
- "Set sweep…" over the runs table gives the selected runs a sweep by hand: type a new name or
  pick an existing one (a job-script sweep's name works too). It is disabled when a selected run
  has a sweep from its job script. "Clear sweep" (shown when every selected run has a sweep set
  by hand) takes them out of it.
- Selected runs can also be dragged from the table (grab any selected row; rows that are not
  selected cannot be dragged, so their text can still be selected). Drop them on a sweep to put
  them in it, on "No sweep" to clear their hand-set sweep, or on a group, the "Sweeps" heading or
  the strip at the end to make a new sweep there: a prompt asks for its name, which must not be
  in use yet. Runs with a sweep from their job script cannot be moved; the strip at the end says so
  while dragging them.

## Project notes

"Notes" in the header opens one note per project, for findings, ideas and open questions. It opens
the notes of the project shown in the runs table, if one is; a run's page links to its project's
notes after the project name.

- The left side lists every project; ✎ marks the ones with a note. A note stays when its project's
  runs are gone.
- The note is Markdown. "Edit | Split | Preview" picks the view: the text, both side by side (the
  preview updates as you type and follows the text's scrolling; stacked on a narrow window), or
  the rendered note. It opens rendered when it has text, or in Split when Split was your last
  choice in this browser tab; a double-click on the rendered note edits it. It saves 800 ms after you stop typing and when you leave
  the editor, like a run's note; an empty note is removed.
- Math is rendered with KaTeX: `$…$` inline, `$$…$$` as a block (put the `$$` on lines of their
  own). Write `\$` for a dollar sign. A formula with an error shows in red, the rest still renders.
  This works in a run's note too.
- A link to a page of the dashboard opens in place: copy a run's address and write
  `[baseline](/run?id=…)`. Other links open in a new tab.
- When the same note was changed in another tab meanwhile, your text is not saved until you pick
  "Keep my text" or "Use the other version".
- Notes live in `annotations.db` (table `experiment_notes`) and are in its backups. The search of
  the runs table does not match them.

## Run descriptions

Off by default; sweeps (above) replace them for now. After each sync or index build, Claude writes a one-line description for each new run (for
example "k = 8, λ = 0.004 (k × λ grid)" or "Ablation: curriculum off") and a summary of each
project. It runs the `claude` CLI with your Claude Code login, so no API key is needed. It is off
unless `config.toml` has a `[describe]` section.

- The summary shows above the runs table when a project is selected in the sidebar.
- The "Description" column is in "Columns ▾", off by default. The run's line also shows at the top
  of "What this run tests" on its page. The search matches it. While descriptions are off, the
  lines already written are kept but not shown.
- A run gets its line once; a later sync never rewrites it. The project's earlier runs and their
  lines go along as context, so a sweep whose runs arrive over several syncs is still labeled as
  one sweep.
- A run whose config could not be read is left out until a later sync or index build reads it.
- "Regenerate" on the summary rewrites the project's summary and the lines of all its runs, after
  you confirm.

```toml
[describe]                           # remove the section to switch off
claude = "~/.local/bin/claude"       # the Claude Code CLI; this is the default
model = "opus"                       # any --model value of the CLI; default "opus"
timeout_minutes = 5                  # per project; default 5
```

Give `claude` as an absolute path or one starting with `~`. A bare `claude` is looked up on the
service's `PATH`, which may not contain `~/.local/bin`.

The CLI runs in `state_dir` and uses your Claude Code setup, including your global settings and
plugins.

**What leaves the computer.** For each project with new runs, one call to Anthropic through your
account sends: the project's name, the config values in which the runs differ, the run names and
IDs, sources, start times and statuses, the lines already written for the project's runs and its
current summary. It sends no checkpoints, logs, videos, images, notes or tags. Config values that are the
same in all runs of the project are not sent, with one exception: a run with a baseline is
compared with that run, so a key where the run differs from its baseline is sent with both values,
even when all runs of the project have the same value for it.

**If it fails** (CLI missing, not logged in, timeout), the error shows above the runs table
and the project keeps its lines and summary. The project is tried again at the earliest 1 hour
after the failed attempt (Regenerate tries at once). The sync, "Sync now" and the renders never
wait for it. A run that Claude's answer leaves out gets no line and is not asked about again until
you Regenerate.

**Cost and time.** Measured on 2026-11-20: one Opus call for 15 runs took 20 s and cost about
$0.13. A sweep that arrives over several syncs costs one call per sync.

## Curves

- Hover over a chart for a tooltip with the step (or time) and each run's value, highest first.
  The other charts of the page show the cursor and the tooltip at the same step (or time).
- Drag across a chart to zoom in; double-click to zoom out again. The other charts of the page
  zoom with it. The zoom stays when you change the smoothing.
- On the compare page, click a run's colored dot to hide the run in the charts, again to show
  it. Alt-click shows only that run; Alt-click it again to show all. A hidden run keeps its color,
  its entry in the header and its row in "Summary" are dimmed, and the visualizations and config
  differences still show it. The hidden runs are kept in the page's URL.
- Smoothing, x axis and log y are one setting for the run page and the compare page. It is kept
  per browser tab, as are the run page's open sections and curve filter.

## Compare

- "Summary", between "Config differences" and the curves, shows each run's value of each shown
  curve: the latest, the max, the min or the mean of the last 100 logged points ("Value"; the
  mean by default). Click a column head to sort by it, again for the other way; "Run" goes back
  to the page's order. A run without that curve shows "–".
- "Visualizations" shows one video or image per run. "Iteration for all runs" lists the iterations
  that at least two runs have visualizations of; each run then shows its visualizations of that
  iteration, or says it has none. By default ("Latest of each") each run shows those of its latest
  checkpoint, or its own files when it has no rendered ones. Under each run's name it says which
  checkpoint's visualizations it shows, e.g. "Iteration 9999 (latest)" or "Other visualizations".
  "Visualization for all runs" lists the names that at least two runs have among the shown ones,
  and shows the chosen one in every run that has it. The other runs keep their own choice. Both
  choices are kept in the page's URL (`visualization`, `iter`).

## Deleting runs

"Delete…" (toolbar of the runs table, right-click menu, "⋯" on a run's page) takes a run out of
the dashboard and out of the sync.

- Nothing is ever deleted on the cluster.
- The run's files on this computer (its folder under `runs/` and its visualizations under `videos/`)
  stay for 30 days (`[trash] keep_days` in `config.toml`). The next sync after that removes them.
  Its Slurm log is left where it is.
- Runs of a `local` source (trained on this computer) have no other copy, so deleting one asks a
  second time with a warning. Its folder moves at once to `.tracker-trash/<experiment>/<run>` in
  the source's folder (`<runs_path>/.tracker-trash/`), where the lab no longer
  finds it; it is a rename on the same disk, never a copy. "Restore" moves it back. After 30 days
  (or "Remove files now…") it is removed for good and can no longer be restored. A local run that
  is still training cannot be deleted; stop the training first. Restore fails, and changes
  nothing, when a folder of the same name is in the way.
- "Deleted runs" in the sidebar lists them. "Restore" brings a run back; "Remove files now…"
  asks first, then frees the disk space at once. Select several runs with their checkboxes to
  restore them, or remove their files, at once.
- A deleted run stays excluded from the sync after its files are gone, so it is not copied
  again. "Restore" lifts that: the next sync copies it again if the cluster still has it.
- Notes, tags, favorites and hand-set sweeps are kept and show again after a restore.
- The list of deleted runs is in `annotations.db`. If you restore an older backup of it, runs
  deleted since then come back at the next index build or sync.

In the runs table, a right-click on a row opens a menu with the same actions as the toolbar. It
applies to the selected runs when the row is one of them, else to that row only.

## Visualizations

A run's visualizations are its videos and images. Put your own in

```
<data_root>/videos/<source>/<experiment>/<run>/
```

(the folder is named `videos`; it holds the images too).

- The dashboard does not create this folder. Create it yourself (`mkdir -p ...`) or let the
  render script do it. The run page's Visualizations panel shows the exact path, with a "Copy path"
  button. While a checkpoint's visualizations are shown, the path is that checkpoint's folder; its
  tooltip names the run's folder, where your own files go.
- Rendered visualizations are in sub-folders, one per checkpoint: `iter_<N>/` with N as 6 digits, e.g.
  `iter_009999/` (see [Rendered visualizations](rendering.md#rendered-visualizations)). Files directly in the run's
  folder are your own; the renderer never changes them.
- Videos ending in `.mp4` or `.webm` and images ending in `.png`, `.jpg`, `.jpeg` or `.webp` are
  listed together, sorted by name; a checkpoint's [overviews](rendering.md#overviews) come first.
  They must be in a format browsers show (for a video H.264 MP4
  or WebM); the dashboard does not convert.
- A video shows in a player. An image shows as a picture, as wide as a video; click it to open it
  at full size in a new browser tab.
- The run page reads the folder each time it loads, so reload the browser after adding a file.
  The count in the runs table updates only at the next index build (sync or service
  restart).
- "Open folder" next to "Copy path" opens the shown folder in the file manager (Files), and
  "Open run folder" in the run page's "⋯" menu opens the run's own folder (its copy from the
  cluster, or for a `local` run its folder in the training logs). The window opens on the
  desktop the dashboard runs on, also when you view the page from another computer through the
  SSH tunnel; your Mac's Finder cannot be reached from the page. A folder that does not exist
  yet is not created; the page says so. The buttons, and "Show in folder" on a run's, a video's or
  an image's right-click menu, are there only while the server can open a window: on Linux while a desktop
  login gives it a display (`gio open`, else `xdg-open`), and on macOS (`open`). The page checks
  again when its window gets focus and every minute, so they appear soon after a desktop login.
- With visualizations of more than one checkpoint, "Checkpoint" next to the path chooses whose
  are shown: "Iteration 9999 (latest)" (the default), an earlier iteration, or "Other visualizations"
  (the files put directly in the run's folder). "Copy path" copies the folder of the shown ones,
  and "Run policy" plays the chosen checkpoint (by default and with "Other visualizations": the newest).
  The choice is kept in the page's URL.
- Each video's controls sit in a bar below it, so nothing covers the picture: play/pause, a seek
  bar, the time (to 1/100 s) and fullscreen. A click on the picture also plays or pauses it.
- Keys: space plays or pauses, ← and → pause and step one frame back or forward. After a click
  on a video they act on that video only; after "Play all", "Pause all" or "To start" on all
  shown videos (space then plays them on from where they are, not from the start). Before
  either, they act on all shown videos on the Visualizations tab and the compare page, and do nothing on
  the Overview. In a text field, a choice list or the speed slider they keep their usual meaning
  (the seek bar steps frames too). The frame length is learned while a video plays at 1× or
  slower; until then a step is 1/50 s, the frame length of the rendered videos. The same holds on
  the compare page.
- For the compare page, see "Compare".

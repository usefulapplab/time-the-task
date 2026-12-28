# Time the Task

A dead-simple timer in the Ubuntu top bar for tracking time spent on your tasks, clients or projects.

Good for attorneys, real estate agents, accountants, consultants, freelancers, contractors, bookkeepers, designers, developers, and anyone who tracks time for clients or projects.

## Using it

- Click the stopwatch icon in the top bar to drop down your tasks.
- Click a task to start timing it. The icon gets a green dot and the top bar shows the task name and elapsed time.
- Click another task to switch: the previous task is stopped and logged to `time_log.csv` automatically, with no pop-ups. Clicking the task that is already running does nothing.
- **Stop Timer** is at the top of the menu (it is greyed out when nothing is running).
- **Today** shows today's total, including the task that is running right now.
- Timing uses the clock, so the timer stays accurate while the app is running. Time the Task never starts counting again by itself when it launches. If the app was closed abruptly (for example by a shutdown, power loss or crash) while a task was running, that session is logged up to the last moment the app recorded it, and the timer starts paused. Closing the lid, suspending or sleeping stops and logs the running task, ending it at the moment the computer went to sleep, so sleep time is not counted. Shutting down, rebooting or logging out also stops and logs the running task. **Quit** stops and logs the running task too.

## Manage Tasks

Open **Manage Tasks…** from the menu:

- **Add**: type a name and press Enter or click **Add**. Blank names and duplicates are ignored.
- **Rename**: double-click a task (or select it and click **Rename** / press F2) and edit it in place.
- **Remove**: select a task and click **Remove** or press Delete.
- **Reorder**: drag rows, or use **Move Up** / **Move Down**.
- **Optional $/hour**: if you bill by the hour, click a task's **Optional $/hour** cell and type a rate (for example `150` or `$150.00`). Leave it blank if you do not charge by the hour. Clear the cell to remove a rate.

Changes are saved to `tasks.txt` immediately and the top-bar menu updates. You can also edit `tasks.txt` by hand (one task per line); the menu reloads it automatically.

## Edit Past Entries

New in 1.0.4. Open **Edit Past Entries…** from the top-bar menu, right under **Manage Tasks…**, to see a day as a column of colored time blocks. Use the arrows to move between days.

- **Resize**: drag the top or bottom edge of a block to change its time, in 5-minute steps. Dragging into a neighboring block moves that block's edge along with it. Dragging inward leaves a gap.
- **Add**: click an empty spot to add a new block.
- **Change, split or delete**: click a block to change its task, split it in two, or delete it.
- **Type exact times (optional)**: click a block and open **Type exact times (optional)**. All fields are optional.

Changes save automatically to `time_log.csv`. Before each save, the previous log is copied to `time_log.csv.bak`.

## Time Summary and export

**Time Summary…** shows time per task as horizontal bars and a table (Task, Total Time, Sessions, Share) for **Today**, **This Week** (Monday to Sunday), **This Month** or **All Time**. The task that is running right now is included.

If any session in the selected range was logged with an optional hourly rate, the table also shows an **Amount** column (hours × the rate logged with each session) and a total amount. Each logged session keeps the rate that was in effect when it started, so changing a rate later never changes earlier entries.

**Export Spreadsheet** saves an `.xlsx` file named `time-the-task-YYYY-MM-DD-HHMMSS.xlsx` to your Downloads folder, with two sheets:

- `Summary`: Task, Total Hours, Total Minutes, Formatted Time, Sessions, Share % (for the selected range)
- `Log`: Date, Task, Start, End, Duration Minutes, Formatted Duration

**Export for QuickBooks (CSV)** is an optional second button next to it. It saves `time-the-task-quickbooks-YYYY-MM-DD-HHMMSS.csv` to your Downloads folder with one row per logged session in the selected range, with the columns Date (MM/DD/YYYY), Name, Customer, Service, Hours, Billable, Hourly Rate, Description. Every field is optional: anything left blank is written as a blank cell, and the file is still exported. Optionally, open **Optional QuickBooks details** at the bottom of Manage Tasks to enter your name and, per task, a Customer Name, a Service Type and Billable (yes/no). Each logged session keeps the details that were in effect when it started.

## Where your data lives

- Snap install: `~/snap/time-the-task/current/`
- Other installs (.deb or source): `~/.local/share/time-the-task/` (or `$XDG_DATA_HOME/time-the-task/`)

Files: `tasks.txt`, `time_log.csv`, `time_log.csv.bak` (after editing past entries), `state.json`, `rates.json` (only if you set an optional hourly rate), and `time-the-task.lock` (keeps a single copy running). A fresh install starts with an empty task list.

## Data Folder (cloud backup)

At the bottom of **Manage Tasks** the **DATA FOLDER** card shows where your `tasks.txt`, `time_log.csv` and `state.json` are stored. Click **Change Folder…** to point it at a folder inside Dropbox, OneDrive, Nextcloud, Syncthing or similar, so your time log is backed up automatically. If the chosen folder is empty, your current files are copied into it; if it already has `tasks.txt` or `time_log.csv`, those files are kept as they are. **Reset** goes back to the default folder.

`prefs.json` (your theme and data-folder choice) and the lock file always stay in the default local folder.

## Start at Login

Tick **Start at Login** in the menu to start Time the Task when you log in; untick it to stop that. The snap saves this in its own folder, `~/snap/time-the-task/current/.config/autostart/time-the-task.desktop`; other installs use `~/.config/autostart/time-the-task.desktop`.

## Install

From the Ubuntu App Center, search for **Time the Task** and click **Install**, or run:

```bash
sudo snap install time-the-task
```

Already installed from the Ubuntu App Center? The snap updates automatically. To update to the latest version now (1.0.4 or newer), run:

```bash
sudo snap refresh time-the-task
```

From source (needs `python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 python3-gi-cairo`):

```bash
./bin/time-the-task
```

## Build

```bash
packaging/build-deb.sh          # writes packages/time-the-task_1.0.4_all.deb
snapcraft                      # builds the .snap (needs snapcraft + LXD or a multipass/remote builder)
python3 -m unittest discover -s tests -v
```

## License

MIT. See `LICENSE`.

Terms and Conditions: https://usefulapplab.github.io/time-the-task/terms.html

Privacy Policy: https://usefulapplab.github.io/time-the-task/privacy.html

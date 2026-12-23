# Checkpoint and Rollback for a Local Content-Creation Agent

A small local app that helps you create content, check drafts, keep versions, and restore an earlier version when a newer draft is not safe to use.

## What it does

- **Create content:** Generate a draft using a model running on your computer through Ollama.
- **Check drafts:** Review a draft for missing required content, repeated sentences, configured warning phrases, and evidence concerns.
- **Keep versions:** Save each draft so you can review how it changed.
- **Protect accepted work:** A draft that fails checks is not automatically treated as safe.
- **Review uncertain results:** Look at drafts that need a person to decide whether they should be accepted.
- **Roll back:** Restore an earlier accepted version instead of keeping a problematic change.
- **View history and results:** Browse the audit events and the evaluation examples included with the project.

Checks are intended to help with review, not guarantee that every statement is true or every issue is detected. Read important content before using or publishing it.

## What you need

- Windows 10/11, macOS, or Linux
- Python 3.10 or newer
- [Ollama](https://ollama.com/download) for local AI draft generation
- Optional: MySQL Server, if you prefer MySQL for checkpoint and audit information instead of the default local SQLite database

## Run on Windows

### 1. Download the model

Install Ollama, open PowerShell, and run:

```powershell
ollama pull qwen2.5:7b
```

Ollama normally runs in the background after installation. If the app cannot connect to it, open another PowerShell window and run `ollama serve`.

### 2. Open the project folder

In PowerShell, move to the folder containing `app.py` and `pyproject.toml`. For example:

```powershell
cd "C:\path\to\checkpoint-rollback-agent"
```

Replace the example path with the folder where you extracted the project.

### 3. Install the app

Run these commands from the project folder:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dashboard]"
```

If PowerShell blocks activation, run this command in the same window and then activate the environment again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

### 4. Start the app

```powershell
python -m streamlit run app.py
```

Open the local address printed in the terminal. It is usually <http://localhost:8501>.

## Using the app

Use the tabs at the top of the app:

- **Create content:** Enter a topic, choose the content type and tone, and provide optional notes or source material. Generate a draft with your local model. You can also enable automatic revisions for clear, fixable issues.
- **Validate a draft:** Check text you already have.
- **Checkpoints & rollback:** Browse saved versions, review candidates, and restore an accepted version.
- **Audit events:** See the recorded actions and decisions for the current workspace.
- **Evaluation dashboard:** View the example evaluation results included with the project.

Use the workspace selector in the left sidebar to keep separate pieces of work apart. Review drafts marked as needing human review rather than accepting them automatically.

## Storage

By default, the app uses SQLite and saves its local working data under `.rollback_agent` in the project folder. Draft text files are kept there too. This is local storage; the folder is ignored by Git so your working drafts are not uploaded when you push the code.

Keep a backup of `.rollback_agent` if you want to preserve your local checkpoint history. Deleting it removes the local history and stored draft artifacts.

## Optional: use MySQL instead of SQLite

SQLite is the default, so you can skip this section if you just want to run the app. To use MySQL, make sure your MySQL server is running and create an empty database (for example, `rollback_agent`) and a MySQL user that is allowed to create and update tables in that database.

In PowerShell, install the MySQL support and set your connection details in the same window you use to start the app:

```powershell
python -m pip install -e ".[dashboard,mysql]"
$env:ROLLBACK_AGENT_DB = "mysql"
$env:MYSQL_HOST = "127.0.0.1"
$env:MYSQL_PORT = "3306"
$env:MYSQL_USER = "your_mysql_username"
$env:MYSQL_PASSWORD = "your_mysql_password"
$env:MYSQL_DATABASE = "rollback_agent"
python -m streamlit run app.py
```

Replace the example username and password with your own MySQL credentials. The database must already exist, but the app creates its required tables automatically. Do not put real passwords in this README or commit them to Git.

MySQL stores checkpoint details and audit events. Draft artifact files remain in the local `.rollback_agent` folder, so back up both the MySQL database and that folder if you need to preserve everything.

## Common problems

- **`python` is not recognized:** Install Python 3.10+ and reopen PowerShell.
- **`streamlit` or a package is missing:** Activate `.venv` and rerun the installation command.
- **The model cannot be reached:** Check that Ollama is running and that `qwen2.5:7b` appears when you run `ollama list`.
- **MySQL connection error:** Check that the server is running, the database exists, and the credentials and permissions are correct. If you use SQLite, remove `$env:ROLLBACK_AGENT_DB = "mysql"` from the current PowerShell session or set it to `sqlite`.
- **Port 8501 is already in use:** Run `python -m streamlit run app.py --server.port 8502` and open the address it prints.

## Run the tests (optional)

Most users do not need to run the tests to launch the app. If you want to check the project, install the test dependency and run:

```powershell
python -m pip install -e ".[test]"
pytest -q
```

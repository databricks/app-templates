# --- diagnostics bootstrap: install crash/exception logging before app code ---
import os as _diag_os
import sys as _diag_sys

_diag_dir = _diag_os.path.dirname(_diag_os.path.abspath(__file__))
if _diag_dir not in _diag_sys.path:
    _diag_sys.path.insert(0, _diag_dir)
import app_diagnostics  # noqa: E402

app_diagnostics.install_diagnostics()
# --- end diagnostics bootstrap ---

import streamlit as st
import psycopg
import os
import time
import uuid
import re
from databricks import sdk
from psycopg import sql
from psycopg_pool import ConnectionPool

MAX_TASK_LENGTH = 500
MARKDOWN_SPECIAL_CHARS = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|~:$])")


def escape_markdown(text):
    """Backslash-escape markdown syntax so stored text renders literally (no links, images or formatting)."""
    return MARKDOWN_SPECIAL_CHARS.sub(r"\\\1", text)

# Database connection setup
workspace_client = sdk.WorkspaceClient()
postgres_password = None
last_password_refresh = 0
connection_pool = None
database_instance_name = os.getenv("LAKEBASE_INSTANCE_NAME")
warned_about_workspace_fallback = False

def refresh_lakebase_credential():
    """Prefer Lakebase credentials and preserve workspace OAuth when discovery is unavailable."""
    global postgres_password, last_password_refresh, database_instance_name
    global warned_about_workspace_fallback
    if postgres_password is None or time.time() - last_password_refresh > 900:
        print("Refreshing Lakebase database credential")
        try:
            if not database_instance_name:
                pg_host = os.getenv("PGHOST", "").lower()
                if not pg_host:
                    raise ValueError("PGHOST is required to connect to Lakebase")
                try:
                    database_instance_name = next(
                        (
                            instance.name
                            for instance in workspace_client.database.list_database_instances()
                            if pg_host in (
                                (instance.read_write_dns or "").lower(),
                                (instance.read_only_dns or "").lower(),
                            )
                        ),
                        None,
                    )
                except Exception:
                    # A bound principal may connect without being allowed to list instances.
                    database_instance_name = None
            if database_instance_name:
                credential = workspace_client.database.generate_database_credential(
                    request_id=str(uuid.uuid4()), instance_names=[database_instance_name]
                )
                if not credential.token:
                    raise ValueError("Lakebase returned an empty credential")
                postgres_password = credential.token
            else:
                if not warned_about_workspace_fallback:
                    print(
                        "WARNING: Cannot resolve the Lakebase instance from PGHOST. "
                        "Using workspace OAuth for compatibility. Set LAKEBASE_INSTANCE_NAME "
                        "to the Provisioned instance name to use database credentials."
                    )
                    warned_about_workspace_fallback = True
                postgres_password = workspace_client.config.oauth_token().access_token
                if not postgres_password:
                    raise ValueError("Workspace OAuth returned an empty token")
            last_password_refresh = time.time()
        except Exception as e:
            st.error(f"❌ Failed to refresh Lakebase credential: {str(e)}")
            st.stop()
    return True

def get_connection_pool():
    """Get or create the connection pool."""
    global connection_pool
    if connection_pool is None:
        if not refresh_lakebase_credential():
            raise RuntimeError("Failed to generate Lakebase credential")
        conn_string = (
            f"dbname={os.getenv('PGDATABASE')} "
            f"user={os.getenv('PGUSER')} "
            f"password={postgres_password} "
            f"host={os.getenv('PGHOST')} "
            f"port={os.getenv('PGPORT')} "
            f"sslmode={os.getenv('PGSSLMODE', 'require')} "
            f"application_name={os.getenv('PGAPPNAME')}"
        )
        connection_pool = ConnectionPool(conn_string, min_size=2, max_size=10)
    return connection_pool

def get_connection():
    """Get a connection from the pool."""
    global connection_pool
    
    # Recreate pool if token expired
    if postgres_password is None or time.time() - last_password_refresh > 900:
        if connection_pool:
            connection_pool.close()
            connection_pool = None
    
    return get_connection_pool().connection()

def get_schema_name():
    """Get the schema name in the format {PGAPPNAME}_schema_{PGUSER}."""
    pgappname = os.getenv("PGAPPNAME", "my_app")
    pguser = os.getenv("PGUSER", "").replace('-', '')
    return f"{pgappname}_schema_{pguser}"

def schema_sql(query):
    """Compose a query, filling {schema} with the app's schema name quoted as a SQL identifier."""
    return sql.SQL(query).format(schema=sql.Identifier(get_schema_name()))

def init_database():
    """Initialize database schema and table."""
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql("CREATE SCHEMA IF NOT EXISTS {schema}"))
            cur.execute(schema_sql("""
                CREATE TABLE IF NOT EXISTS {schema}.todos (
                    id SERIAL PRIMARY KEY,
                    task TEXT NOT NULL,
                    completed BOOLEAN DEFAULT FALSE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """))
            conn.commit()
            return True

def add_todo(task):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql("INSERT INTO {schema}.todos (task) VALUES (%s)"), (task.strip(),))
            conn.commit()

def get_todos():
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql("SELECT id, task, completed, created_at FROM {schema}.todos ORDER BY created_at DESC"))
            return cur.fetchall()

def toggle_todo(todo_id):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql("UPDATE {schema}.todos SET completed = NOT completed WHERE id = %s"), (todo_id,))
            conn.commit()


def delete_todo(todo_id):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql("DELETE FROM {schema}.todos WHERE id = %s"), (todo_id,))
            conn.commit()

@st.fragment
def display_todos():
    st.subheader("📋 Your Todos")
    
    todos = get_todos()
    
    if not todos:
        st.info("🎉 No todos yet! Add one above to get started.")
    else:
        for todo_id, task, completed, created_at in todos:
            col1, col2, col3 = st.columns([0.1, 0.7, 0.2])
            
            with col1:
                if st.checkbox("", value=completed, key=f"check_{todo_id}"):
                    if not completed:
                        toggle_todo(todo_id)
                        st.rerun(scope="fragment")
                elif completed:
                    toggle_todo(todo_id)
                    st.rerun(scope="fragment")
            
            with col2:
                st.markdown(f"~~{escape_markdown(task)}~~ ✅" if completed else escape_markdown(task))
                st.caption(f"Created: {created_at.strftime('%Y-%m-%d %H:%M')}")
            
            with col3:
                if st.button("🗑️", key=f"delete_{todo_id}"):
                    delete_todo(todo_id)
                    st.rerun(scope="fragment")


# Streamlit UI
def main():
    st.set_page_config(
        page_title="Todo List App",
        page_icon="✅",
        layout="wide"
    )
    
    st.title("📝 Todo List App")
    st.markdown("---")
    
    # Initialize database
    if not init_database():
        st.stop()
    
    # Add new todo section
    st.subheader("➕ Add New Todo")
    with st.form("add_todo_form", clear_on_submit=True):
        new_task = st.text_input("Enter a new task:", placeholder="What do you need to do?", max_chars=MAX_TASK_LENGTH)
        submitted = st.form_submit_button("Add Todo", type="primary")
        
        if submitted and new_task.strip():
            if len(new_task.strip()) > MAX_TASK_LENGTH:
                st.error(f"❌ Tasks can be at most {MAX_TASK_LENGTH} characters.")
            elif add_todo(new_task.strip()):
                st.success("✅ Todo added successfully!")
    
    st.markdown("---")
    
    display_todos()

if __name__ == "__main__":
    main() 
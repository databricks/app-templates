# --- diagnostics bootstrap: install crash/exception logging before app code ---
import os as _diag_os
import sys as _diag_sys

_diag_dir = _diag_os.path.dirname(_diag_os.path.abspath(__file__))
if _diag_dir not in _diag_sys.path:
    _diag_sys.path.insert(0, _diag_dir)
import app_diagnostics  # noqa: E402

app_diagnostics.install_diagnostics()
# --- end diagnostics bootstrap ---

import dash
from dash import html, dcc, Input, Output, State, callback_context
import json
import logging
import psycopg
import os
import time
import uuid
from databricks import sdk
from psycopg import sql
from psycopg_pool import ConnectionPool

import security

logger = logging.getLogger(__name__)

MAX_TASK_LENGTH = 500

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
            print(f"❌ Failed to refresh Lakebase credential: {str(e)}")
            return False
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
    try:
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
    except Exception as e:
        print(f"Database initialization error: {e}")
        return False

def add_todo(task):
    """Add a new todo item."""
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(schema_sql("INSERT INTO {schema}.todos (task) VALUES (%s)"), (task.strip(),))
                conn.commit()
                return True
    except Exception as e:
        print(f"Add todo error: {e}")
        return False

def get_todos():
    """Get all todo items."""
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(schema_sql("SELECT id, task, completed, created_at FROM {schema}.todos ORDER BY created_at DESC"))
                return cur.fetchall()
    except Exception as e:
        print(f"Get todos error: {e}")
        return []

def toggle_todo(todo_id):
    """Toggle the completed status of a todo item."""
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(schema_sql("UPDATE {schema}.todos SET completed = NOT completed WHERE id = %s"), (todo_id,))
                conn.commit()
                return True
    except Exception as e:
        print(f"Toggle todo error: {e}")
        return False

def delete_todo(todo_id):
    """Delete a todo item."""
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(schema_sql("DELETE FROM {schema}.todos WHERE id = %s"), (todo_id,))
                conn.commit()
                return True
    except Exception as e:
        print(f"Delete todo error: {e}")
        return False

# Initialize Dash app
app = dash.Dash(__name__)

# Initialize database
if not init_database():
    print("Failed to initialize database")

# App layout
app.layout = html.Div([
    html.H1("📝 Todo List App", style={'textAlign': 'center', 'marginBottom': '30px'}),
    
    # Add new todo section
    html.Div([
        html.H3("➕ Add New Todo"),
        dcc.Input(
            id='new-todo-input',
            type='text',
            placeholder='What do you need to do?',
            maxLength=MAX_TASK_LENGTH,
            style={'width': '70%', 'padding': '10px', 'marginRight': '10px'}
        ),
        html.Button(
            'Add Todo',
            id='add-todo-button',
            n_clicks=0,
            style={'padding': '10px 20px', 'backgroundColor': '#007bff', 'color': 'white', 'border': 'none', 'borderRadius': '5px'}
        ),
        html.Div(id='add-todo-message', style={'marginTop': '10px'})
    ], style={'marginBottom': '30px', 'padding': '20px', 'backgroundColor': '#f8f9fa', 'borderRadius': '10px'}),
    
    html.Hr(),
    
    # Todo list section
    html.Div([
        html.H3("📋 Your Todos"),
        html.Div(id='todos-container')
    ]),
    
    # Store for tracking changes
    dcc.Store(id='todos-store')
], style={'maxWidth': '800px', 'margin': '0 auto', 'padding': '20px'})

def parse_todo_id(component_id):
    """Return the integer todo id from a pattern-matching component id sent by the client."""
    todo_id = json.loads(component_id)['index']
    if isinstance(todo_id, bool) or not isinstance(todo_id, int):
        raise TypeError(f"todo id must be an integer, got {type(todo_id).__name__}")
    return todo_id

@app.callback(
    Output('todos-store', 'data'),
    [Input('add-todo-button', 'n_clicks'),
     Input('new-todo-input', 'n_submit'),
     Input({'type': 'todo-checkbox', 'index': dash.ALL}, 'value'),
     Input({'type': 'delete-button', 'index': dash.ALL}, 'n_clicks')],
    [State('new-todo-input', 'value')],
    prevent_initial_call=False
)
def manage_todos_store(add_clicks, submit_clicks, checkbox_values, delete_clicks, new_todo):
    """Manage todos store - handles initial load, adding, toggling, and deleting todos."""
    ctx = callback_context
    
    # Initial load - no triggers
    if not ctx.triggered:
        return get_todos()
    
    triggered_id = ctx.triggered[0]['prop_id'].split('.')[0]
    
    # Handle adding new todo (both button click and Enter key)
    if (triggered_id == 'add-todo-button' or triggered_id == 'new-todo-input') and isinstance(new_todo, str) and new_todo.strip():
        if len(new_todo.strip()) <= MAX_TASK_LENGTH and add_todo(new_todo.strip()):
            return get_todos()
    
    # Handle checkbox toggle
    elif 'todo-checkbox' in triggered_id:
        try:
            todo_id = parse_todo_id(triggered_id)
            if toggle_todo(todo_id):
                return get_todos()
        except (ValueError, KeyError, TypeError):
            logger.exception("Ignoring toggle for invalid component id %r", triggered_id)
    
    # Handle delete
    elif 'delete-button' in triggered_id:
        try:
            todo_id = parse_todo_id(triggered_id)
            if delete_todo(todo_id):
                return get_todos()
        except (ValueError, KeyError, TypeError):
            logger.exception("Ignoring delete for invalid component id %r", triggered_id)
    
    return dash.no_update

@app.callback(
    [Output('todos-container', 'children'),
     Output('add-todo-message', 'children'),
     Output('new-todo-input', 'value')],
    [Input('todos-store', 'data'),
     Input('add-todo-button', 'n_clicks'),
     Input('new-todo-input', 'n_submit')],
    [State('new-todo-input', 'value')]
)
def update_todos_display(todos_data, add_clicks, submit_clicks, new_todo):
    """Update the display of todos and handle add todo messages."""
    ctx = callback_context
    triggered_id = ctx.triggered[0]['prop_id'].split('.')[0] if ctx.triggered else None
    
    # Handle adding new todo message and clear input (both button click and Enter key)
    if (triggered_id == 'add-todo-button' or triggered_id == 'new-todo-input') and isinstance(new_todo, str) and len(new_todo.strip()) > MAX_TASK_LENGTH:
        return display_todos(todos_data), f"Todos can be at most {MAX_TASK_LENGTH} characters.", dash.no_update
    if (triggered_id == 'add-todo-button' or triggered_id == 'new-todo-input') and isinstance(new_todo, str) and new_todo.strip():
        # Clear the input field after adding
        return display_todos(todos_data), "", ""
    
    return display_todos(todos_data), "", ""

def display_todos(todos_data):
    """Display todos in the UI."""
    if not todos_data:
        return html.Div("🎉 No todos yet! Add one above to get started.", 
                       style={'textAlign': 'center', 'color': '#6c757d', 'fontStyle': 'italic'})
    
    todo_items = []
    for todo_id, task, completed, created_at in todos_data:
        todo_item = html.Div([
            html.Div([
                # Checkbox
                dcc.Checklist(
                    id={'type': 'todo-checkbox', 'index': todo_id},
                    options=[{'label': '', 'value': 'completed'}],
                    value=['completed'] if completed else [],
                    style={'display': 'inline-block', 'marginRight': '10px'}
                ),
                # Task text
                html.Span(
                    task,
                    style={
                        'textDecoration': 'line-through' if completed else 'none',
                        'color': '#6c757d' if completed else 'black',
                        'flex': '1'
                    }
                ),
                # Delete button
                html.Button(
                    "🗑️",
                    id={'type': 'delete-button', 'index': todo_id},
                    style={
                        'backgroundColor': 'transparent',
                        'border': 'none',
                        'fontSize': '16px',
                        'cursor': 'pointer',
                        'marginLeft': '10px'
                    }
                )
            ], style={'display': 'flex', 'alignItems': 'center', 'padding': '10px', 'borderBottom': '1px solid #eee'})
        ])
        todo_items.append(todo_item)
    
    return todo_items

security.init_app(app.server, extra_script_sources=app.csp_hashes())

if __name__ == '__main__':
    # Databricks Apps sets PORT for Dash but not a host, and Dash defaults to
    # 127.0.0.1, so bind all interfaces. Debug mode stays off (it exposes the
    # Werkzeug debugger); set DASH_DEBUG=true to enable it for local development.
    app.run(host=os.getenv("HOST", "0.0.0.0"))
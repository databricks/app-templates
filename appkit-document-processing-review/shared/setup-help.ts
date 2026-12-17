/**
 * What the first-run panel shows when the approval log or view is missing.
 * Built by `server/first-run.ts`, rendered by `FirstRunPanel.tsx`.
 *
 *  - `setup`: the input has the two columns, so this is setup.sql filled in
 *    for it, ready to paste into the SQL editor.
 *  - `columns`: the input has other column names, so this is a view that
 *    renames them, filled in only where the choice is unambiguous.
 *  - `no-input`: the input's columns can't be read: it doesn't exist, or the
 *    signed-in user can't see it.
 *  - `unknown`: something else went wrong, so there is nothing specific to show.
 *
 * The app never runs any of it. Setup runs as whoever pastes it, so the app
 * needs no CREATE on the schema.
 */
export interface Column {
  name: string;
  type: string;
}

export type SetupHelp =
  | { kind: 'setup'; sql: string }
  | { kind: 'columns'; found: Column[]; sql: string }
  | { kind: 'no-input' }
  | { kind: 'unknown' };

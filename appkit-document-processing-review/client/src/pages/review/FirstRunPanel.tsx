import { useState } from 'react';
import { Button } from '@databricks/appkit-ui/react';
import type { SetupHelp } from '../../../../shared/setup-help';

export type { SetupHelp };

/**
 * The queue's error state. For a missing approval log or view it shows the SQL
 * to run, filled in for the bound table, so an app installed from the gallery
 * can be set up from the SQL editor without a local clone. The app itself
 * never runs it.
 */
export function FirstRunPanel({ error, setup }: { error: string; setup?: SetupHelp }) {
  return (
    <div className="rounded-md bg-destructive/10 p-4 text-sm text-destructive">
      <p className="font-semibold">{error}</p>
      {setup?.kind === 'setup' && (
        <>
          <p className="mt-1 text-xs">
            Run this once in the SQL editor, as someone with <code>CREATE TABLE</code> on the schema, then reload. Or
            run <code>npm run setup</code> from a local clone. If someone has already run setup, don&apos;t run it
            again: you are missing access instead, so ask them for <code>SELECT</code> on the <code>_approved</code>{' '}
            view and <code>MODIFY</code> and <code>SELECT</code> on the <code>_approved_log</code> table.
          </p>
          <SqlBlock sql={setup.sql} />
        </>
      )}
      {setup?.kind === 'columns' && (
        <>
          <p className="mt-1 text-xs">
            The input needs an <code>id</code> column and a VARIANT <code>response</code> column. It has:{' '}
            {setup.found.map((c) => `${c.name} ${c.type}`).join(', ')}. Create a view that renames them, bind the
            app&apos;s <code>table</code> resource to it, then reload to get the setup SQL for the view.
          </p>
          <SqlBlock sql={setup.sql} />
        </>
      )}
      {setup?.kind === 'no-input' && (
        <p className="mt-1 text-xs">
          The input table doesn&apos;t exist, or you can&apos;t read it. Bind the app&apos;s <code>table</code> resource
          to your AI function output (<code>id</code>, <code>response VARIANT</code>), or ask its owner for{' '}
          <code>SELECT</code>.
        </p>
      )}
      {(!setup || setup.kind === 'unknown') && (
        <p className="mt-1 text-xs">
          Bind the app&apos;s <code>table</code> resource to your AI function output (<code>id</code>,{' '}
          <code>response VARIANT</code>), then run <code>setup/setup.sql</code> for it, or <code>npm run setup</code>{' '}
          from a local clone.
        </p>
      )}
    </div>
  );
}

function SqlBlock({ sql }: { sql: string }) {
  const [copy, setCopy] = useState<'idle' | 'copied' | 'failed'>('idle');
  return (
    <div className="mt-2">
      <pre className="max-h-80 overflow-auto rounded bg-background p-3 font-mono text-xs text-foreground">{sql}</pre>
      <Button
        variant="outline"
        size="sm"
        className="mt-2"
        onClick={() => {
          // The clipboard API is missing outside a secure context and can be
          // refused, so say so rather than failing silently.
          if (!navigator.clipboard) {
            setCopy('failed');
            return;
          }
          navigator.clipboard.writeText(sql).then(
            () => setCopy('copied'),
            () => setCopy('failed')
          );
        }}
      >
        {copy === 'copied' ? 'Copied' : 'Copy SQL'}
      </Button>
      {copy === 'failed' && <span className="ml-2 text-xs">Couldn&apos;t copy: select the SQL above and copy it.</span>}
    </div>
  );
}

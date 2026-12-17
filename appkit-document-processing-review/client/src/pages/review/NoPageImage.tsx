/**
 * Shown where a page would be. Says why there isn't one: both usual causes are
 * upstream of the app, so the text is for whoever set it up, and names the
 * README section with the fix.
 */
export function NoPageImage({ hasValues }: { hasValues: boolean }) {
  return (
    <div className="flex flex-1 items-center justify-center p-6 text-center text-sm text-muted-foreground">
      {hasValues ? (
        <p className="max-w-md">
          This output has no page image paths. They come from <code>ai_parse_document</code> run with{' '}
          <code>imageOutputPath</code> (<code>image_output_path</code> in an AI Function task), and{' '}
          <code>ai_extract</code> passes them on when it reads that output; <code>ai_classify</code> doesn&apos;t. For
          whoever set up this app: see &quot;Classify output with page images&quot; in the README.
        </p>
      ) : (
        <p className="max-w-md">This document has no values to review.</p>
      )}
    </div>
  );
}

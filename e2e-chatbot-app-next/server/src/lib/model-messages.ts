import { convertToModelMessages } from 'ai';
import { omitOldImages } from '@databricks/chatbot-core/image-history';

/**
 * Converts the chat's UI messages into the model messages sent to the provider.
 *
 * Image and file parts in user turns older than the latest
 * IMAGE_HISTORY_USER_TURNS are replaced with a text placeholder (#368), so the
 * agent request does not grow by one image per turn. The UI messages passed in
 * are not changed, and neither is any stored history.
 *
 * Tool calls that never got a result are dropped (`ignoreIncompleteToolCalls`).
 * Providers reject a tool call with no matching result, and the history can
 * carry one when a stream was interrupted mid-tool-call, or when a client
 * resends a stale copy of a call that has since completed.
 */
export function toModelMessages(
  uiMessages: Parameters<typeof convertToModelMessages>[0],
) {
  return convertToModelMessages(omitOldImages(uiMessages), {
    ignoreIncompleteToolCalls: true,
  });
}

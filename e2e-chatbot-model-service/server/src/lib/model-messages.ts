import { convertToModelMessages } from 'ai';
import { omitOldImages } from '@databricks/chatbot-core/image-history';

/**
 * Converts the chat's UI messages into the model messages sent to the model
 * service.
 *
 * Image and file parts in user turns older than the latest
 * IMAGE_HISTORY_USER_TURNS are replaced with a text placeholder (#368), so the
 * request does not grow by one image per turn. The UI messages passed in are
 * not changed, and neither is any stored history.
 */
export function toModelMessages(
  uiMessages: Parameters<typeof convertToModelMessages>[0],
) {
  return convertToModelMessages(omitOldImages(uiMessages));
}

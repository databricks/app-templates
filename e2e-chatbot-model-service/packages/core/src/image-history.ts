/**
 * How many of the latest user turns keep their image and file parts when the
 * history is sent to the agent. Older user turns keep their text, and each
 * image or file part is replaced by a short text placeholder.
 *
 * Agent backends cap the request body (the OpenAI Agents SDK templates allow
 * 32 MiB), and inline base64 images are about 3.4 MiB each, so resending every
 * image on every turn ends a long chat with 413s (#368).
 */
export const IMAGE_HISTORY_USER_TURNS = 2;

const OMITTED_IMAGE_TEXT = '[image omitted]';
const OMITTED_FILE_TEXT = '[file omitted]';

type LooseMessage = { role: string; parts: unknown[] };
type LoosePart = { type: string; mediaType?: string };

/**
 * Returns the messages with image and file parts replaced in user turns older
 * than the latest IMAGE_HISTORY_USER_TURNS. Only user messages are changed, so
 * assistant messages, text, and tool calls are unchanged. The input is never
 * mutated, and messages with nothing to replace are returned as-is.
 *
 * Use it on a copy of the history: the UI keeps its images, and so does any
 * stored history. Persisting a trimmed copy would overwrite the stored parts.
 */
export function omitOldImages<M extends LooseMessage>(messages: M[]): M[] {
  // Index of the oldest user message still inside the window. With fewer user
  // turns than the window, the cutoff stays at 0 and nothing is replaced.
  let userTurns = 0;
  let cutoff = 0;
  for (let i = messages.length - 1; i >= 0; i--) {
    if (
      messages[i].role === 'user' &&
      ++userTurns === IMAGE_HISTORY_USER_TURNS
    ) {
      cutoff = i;
      break;
    }
  }

  return messages.map((message, index) => {
    if (index >= cutoff || message.role !== 'user') return message;
    const parts = message.parts as LoosePart[];
    if (!parts.some((part) => part.type === 'file')) return message;
    return {
      ...message,
      parts: parts.map((part) =>
        part.type === 'file'
          ? {
              type: 'text',
              text: part.mediaType?.startsWith('image/')
                ? OMITTED_IMAGE_TEXT
                : OMITTED_FILE_TEXT,
            }
          : part,
      ),
    } as M;
  });
}

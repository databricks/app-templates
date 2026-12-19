import { expect, test } from '@playwright/test';
import { convertToModelMessages } from 'ai';
import { toModelMessages } from '../../server/src/lib/model-messages';

type UIMessages = Parameters<typeof convertToModelMessages>[0];

function toolPart(state: string, extra: Record<string, unknown> = {}) {
  return {
    type: 'dynamic-tool',
    toolName: 'search',
    toolCallId: 'call-1',
    input: { q: 'x' },
    state,
    ...extra,
  };
}

function history(...assistantParts: unknown[]): UIMessages {
  return [
    { id: 'u1', role: 'user', parts: [{ type: 'text', text: 'hi' }] },
    { id: 'a1', role: 'assistant', parts: assistantParts },
  ] as unknown as UIMessages;
}

function count(
  messages: Awaited<ReturnType<typeof toModelMessages>>,
  type: string,
) {
  return messages
    .flatMap((m) => (Array.isArray(m.content) ? m.content : []))
    .filter((part) => (part as { type: string }).type === type).length;
}

test.describe('toModelMessages (#254)', () => {
  test('drops a tool call that never got a result', async () => {
    const messages = await toModelMessages(
      history(toolPart('input-available')),
    );
    expect(count(messages, 'tool-call')).toBe(0);
    expect(count(messages, 'tool-result')).toBe(0);
  });

  test('sends one call and one result for a duplicated toolCallId', async () => {
    const messages = await toModelMessages(
      history(
        toolPart('input-available'),
        toolPart('output-available', { output: { hits: 1 } }),
      ),
    );
    expect(count(messages, 'tool-call')).toBe(1);
    expect(count(messages, 'tool-result')).toBe(1);
  });

  test('keeps a completed tool call and its result', async () => {
    const messages = await toModelMessages(
      history(toolPart('output-available', { output: { hits: 1 } })),
    );
    expect(count(messages, 'tool-call')).toBe(1);
    expect(count(messages, 'tool-result')).toBe(1);
  });

  test('leaves responded and denied approvals as they were', async () => {
    for (const part of [
      toolPart('approval-responded', {
        approval: { id: 'ap-1', approved: true },
      }),
      toolPart('output-denied', { approval: { id: 'ap-1', approved: false } }),
    ]) {
      const withOption = await toModelMessages(history(part));
      const without = await convertToModelMessages(history(part));
      expect(withOption).toEqual(without);
    }
  });
});

const IMAGE_URL = `data:image/png;base64,${'A'.repeat(64)}`;

/** A user turn with text and an inline image, then an assistant reply. */
function imageTurn(n: number): UIMessages[number][] {
  return [
    {
      id: `u${n}`,
      role: 'user',
      parts: [
        { type: 'text', text: `question ${n}` },
        {
          type: 'file',
          mediaType: 'image/png',
          url: IMAGE_URL,
          name: `${n}.png`,
        },
      ],
    },
    {
      id: `a${n}`,
      role: 'assistant',
      parts: [
        { type: 'text', text: `answer ${n}` },
        toolPart('output-available', {
          toolCallId: `call-${n}`,
          output: { hits: n },
        }),
      ],
    },
  ] as unknown as UIMessages[number][];
}

function fiveImageTurns(): UIMessages {
  return [1, 2, 3, 4, 5].flatMap(imageTurn) as unknown as UIMessages;
}

function userTexts(messages: Awaited<ReturnType<typeof toModelMessages>>) {
  return messages
    .filter((m) => m.role === 'user')
    .map((m) =>
      (m.content as Array<{ type: string; text?: string }>).map((part) =>
        part.type === 'text' ? part.text : part.type,
      ),
    );
}

test.describe('toModelMessages image history (#368)', () => {
  test('keeps images only in the latest 2 user turns', async () => {
    const messages = await toModelMessages(fiveImageTurns());

    // Turns 4 and 5 keep their image; turns 1-3 do not.
    expect(count(messages, 'file')).toBe(2);
    expect(userTexts(messages)).toEqual([
      ['question 1', '[image omitted]'],
      ['question 2', '[image omitted]'],
      ['question 3', '[image omitted]'],
      ['question 4', 'file'],
      ['question 5', 'file'],
    ]);
  });

  test('keeps text, roles and tool calls unchanged', async () => {
    const messages = await toModelMessages(fiveImageTurns());
    // Each turn is a user message, an assistant message, and its tool result.
    expect(messages.map((m) => m.role)).toEqual(
      [1, 2, 3, 4, 5].flatMap(() => ['user', 'assistant', 'tool']),
    );
    expect(count(messages, 'tool-call')).toBe(5);
    expect(count(messages, 'tool-result')).toBe(5);

    const assistantTexts = messages
      .filter((m) => m.role === 'assistant')
      .flatMap((m) => m.content as Array<{ type: string; text?: string }>)
      .filter((part) => part.type === 'text')
      .map((part) => part.text);
    expect(assistantTexts).toEqual([
      'answer 1',
      'answer 2',
      'answer 3',
      'answer 4',
      'answer 5',
    ]);
  });

  test('a text-only conversation is unchanged', async () => {
    const textOnly = [
      { id: 'u1', role: 'user', parts: [{ type: 'text', text: 'hi' }] },
      { id: 'a1', role: 'assistant', parts: [{ type: 'text', text: 'hello' }] },
      { id: 'u2', role: 'user', parts: [{ type: 'text', text: 'again' }] },
    ] as unknown as UIMessages;
    expect(await toModelMessages(textOnly)).toEqual(
      await convertToModelMessages(textOnly, {
        ignoreIncompleteToolCalls: true,
      }),
    );
  });

  test('does not change the UI messages it is given', async () => {
    const messages = fiveImageTurns();
    const before = JSON.stringify(messages);
    await toModelMessages(messages);
    expect(JSON.stringify(messages)).toBe(before);
  });
});

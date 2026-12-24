/**
 * For tests that use the store and its socket: import this file first. The
 * client's options must be set before the store loads; nothing connects.
 */
import { parseConfig, setConfig } from '../../src/config'

setConfig(parseConfig(['--port', '1'], {}))

/** Deliver a message to the store as if the backend had sent it, and wait
 *  until its listeners have seen it. */
export async function receive(message: { type: string; data: unknown }): Promise<void> {
  const { getSocketClient } = await import('../../../browser/frontend/src/store/socket/socketInstance')
  const client = getSocketClient() as unknown as { rawHandlers: Set<(message: unknown) => void> }
  for (const listener of client.rawHandlers) listener(message)
  await new Promise(resolve => setTimeout(resolve, 60))
}

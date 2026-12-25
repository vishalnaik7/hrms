import { vi } from "vitest";

export type Handler = (init?: RequestInit, url?: URL) => Response | Promise<Response>;

/**
 * Answer fetch calls by "METHOD /path" (query string ignored); anything unexpected fails
 * the test with the request it did not expect.
 */
export function routeFetch(fetchMock: ReturnType<typeof vi.fn<typeof fetch>>, handlers: Record<string, Handler>) {
  fetchMock.mockImplementation(async (input, init) => {
    const url = new URL(String(input), "http://test");
    const key = `${init?.method ?? "GET"} ${url.pathname}`;
    const handler = handlers[key];
    if (!handler) throw new Error(`Unexpected request ${key}`);
    return handler(init, url);
  });
}

export const page = <T,>(items: T[]) => ({ items, total: items.length, page: 1, page_size: 25, pages: items.length ? 1 : 0 });

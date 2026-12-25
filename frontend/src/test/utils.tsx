import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ComponentType, ReactElement, ReactNode } from "react";
import { createMemoryRouter, RouterProvider, type RouteObject } from "react-router";

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

export function apiError(status: number, code: string, message: string, details: unknown[] = []): Response {
  return jsonResponse({ error: { code, message, details, request_id: "test" } }, status);
}

/**
 * Render a tree inside a fresh QueryClient and an in-memory router. ``path`` is the route
 * pattern the tree is mounted at; ``url`` (default: ``path``) is the starting location,
 * which may carry a query string.
 */
export function renderWithProviders(
  ui: ReactElement,
  {
    path = "/",
    url,
    routes = [] as RouteObject[],
    wrapper: Wrapper = ({ children }: { children: ReactNode }) => <>{children}</>,
  }: { path?: string; url?: string; routes?: RouteObject[]; wrapper?: ComponentType<{ children: ReactNode }> } = {},
) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const router = createMemoryRouter([{ path, element: ui }, ...routes], { initialEntries: [url ?? path] });
  return {
    queryClient,
    router,
    ...render(
      <QueryClientProvider client={queryClient}>
        <Wrapper>
          <RouterProvider router={router} />
        </Wrapper>
      </QueryClientProvider>,
    ),
  };
}

import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api } from "./client";

function serve(answer: () => Promise<Response>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(answer);
}

describe("the generated API functions", () => {
  afterEach(() => vi.restoreAllMocks());

  it("encode an ID in the path once (CZPTT IDs contain %)", async () => {
    const get = serve(async () => Response.json({}));
    await api.trip("czptt:KT%2F1", "2026-12-22", { include: "run" });
    expect(get.mock.lastCall?.[0]).toBe("/api/v1/trips/czptt%3AKT%252F1/2026-12-22?include=run");
  });

  it("repeat a list's parameter and leave out what is undefined", async () => {
    const get = serve(async () => Response.json({}));
    await api.circulations({
      source: "duk",
      date: "2026-12-22",
      agency_id: ["a", "b"],
      mode: undefined,
    });
    expect(get.mock.lastCall?.[0]).toBe(
      "/api/v1/circulations?source=duk&date=2026-12-22&agency_id=a&agency_id=b",
    );
  });

  it("revalidate every answer and can be cancelled", async () => {
    const get = serve(async () => Response.json({}));
    const { signal } = new AbortController();
    await api.status({ signal });
    expect(get.mock.lastCall?.[1]).toMatchObject({ cache: "no-cache", signal });
  });

  it("throw the API's problem, or the status alone, or the network's own error", async () => {
    serve(async () =>
      Response.json({ title: "Not Found", detail: "No such stop" }, { status: 404 }),
    );
    await expect(api.stopPlace("x")).rejects.toMatchObject({
      status: 404,
      message: "No such stop",
    });
    serve(async () => new Response("<html>", { status: 502 }));
    await expect(api.stopPlace("x")).rejects.toEqual(new ApiError(502, null));
    serve(() => Promise.reject(new TypeError("Failed to fetch")));
    await expect(api.stopPlace("x")).rejects.toBeInstanceOf(TypeError);
  });
});

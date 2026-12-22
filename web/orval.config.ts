import { defineConfig } from "orval";

// `npm run gen:api`: the API's types and one function per endpoint from the committed OpenAPI
// document (CI fails when they do not match it). The app imports them from src/api/client.ts;
// every request goes through src/api/request.ts.
export default defineConfig({
  api: {
    input: { target: "./openapi.json", filters: { mode: "exclude", tags: ["debug"] } },
    output: {
      target: "src/api/generated.ts",
      client: "fetch",
      urlEncodeParameters: true,
      override: {
        fetch: { includeHttpResponseReturnType: false },
        mutator: { path: "src/api/request.ts", name: "request" },
        // FastAPI's IDs end in the path ("status_api_v1_status_get"): the function's name only.
        operationName: (operation) =>
          operation
            .operationId!.replace(/_api_v1_.*$/, "")
            .replace(/_(.)/g, (_, c) => c.toUpperCase()),
      },
    },
  },
});

import { describe, expect, test } from "vitest";
import { ApiError } from "../api/client";
import { queryFailure } from "./queryFailure";

describe("queryFailure", () => {
  const error = new Error("offline");

  test("an error without data replaces the page", () => {
    expect(queryFailure({ error, data: undefined })).toEqual({ page: error, refresh: null });
  });

  test("an error with data is a failed refresh", () => {
    expect(queryFailure({ error, data: { name: "run" } })).toEqual({ page: null, refresh: error });
  });

  test("with goneOn404, a 404 replaces the page even with data: the thing is gone", () => {
    const gone = new ApiError(404, "unknown run");
    expect(queryFailure({ error: gone, data: { name: "run" } }, { goneOn404: true })).toEqual({ page: gone, refresh: null });
  });

  test("without goneOn404, a 404 with data is a failed refresh", () => {
    const gone = new ApiError(404, "no route");
    expect(queryFailure({ error: gone, data: { name: "run" } })).toEqual({ page: null, refresh: gone });
  });

  test("another API error with data is a failed refresh", () => {
    const boom = new ApiError(500, "boom");
    expect(queryFailure({ error: boom, data: { name: "run" } })).toEqual({ page: null, refresh: boom });
  });

  test("no error, no failure", () => {
    expect(queryFailure({ error: null, data: undefined })).toEqual({ page: null, refresh: null });
  });
});

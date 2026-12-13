import { request } from "../community/api"

export { ApiError as AdminApiError } from "../community/api"

// Keep CSRF explicit at admin call sites and share the JSON response checks.
export const adminApi: <T>(url: string, csrf: string, init?: RequestInit) => Promise<T> = request

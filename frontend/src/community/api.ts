import { useEffect, useState } from "react"
import { apiLanguage, useLanguage } from "../i18n"

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message)
  }
}

export async function request<T>(url: string, csrf = "", init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  headers.set("Accept", "application/json")
  headers.set("Accept-Language", apiLanguage())
  if (init.body) headers.set("Content-Type", "application/json")
  if (init.method && !["GET", "HEAD"].includes(init.method.toUpperCase()))
    headers.set("X-CSRF-Token", csrf)
  const response = await fetch(url, { ...init, headers, credentials: "same-origin" })
  // A truncated 2xx response must never be treated as a successful write or
  // replace a previously loaded resource with a fabricated empty payload.
  if (response.ok) return response.json()
  const data = await response.json().catch(() => null)
  const detail = data?.detail
  const message = [detail, detail?.message, data?.message].find((item) => typeof item === "string")
  throw new ApiError(message ?? `HTTP ${response.status}`, response.status)
}

export function useResource<T>(url: string, { reloadOnLanguageChange = true } = {}) {
  const { language } = useLanguage()
  const requestLanguage = reloadOnLanguageChange ? language : null
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState("")
  const [errorStatus, setErrorStatus] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    let active = true
    setData(null)
    setError("")
    setErrorStatus(null)
    setLoading(true)
    // Release the loading state even when a proxy or fetch implementation never
    // settles. The aborted signal also prevents a late response from winning.
    const timeout = window.setTimeout(() => {
      if (!active) return
      controller.abort()
      setError(language === "ru" ? "Превышено время ожидания ответа" : "The request timed out")
      setLoading(false)
    }, 12000)
    request<T>(url, "", { signal: controller.signal })
      .then((value) => {
        if (active && !controller.signal.aborted) setData(value)
      })
      .catch((reason) => {
        if (!active || controller.signal.aborted) return
        setError((reason as Error).message)
        if (reason instanceof ApiError) setErrorStatus(reason.status)
      })
      .finally(() => {
        window.clearTimeout(timeout)
        if (active && !controller.signal.aborted) setLoading(false)
      })
    return () => {
      active = false
      window.clearTimeout(timeout)
      controller.abort()
    }
  }, [url, requestLanguage, revision])
  return {
    data,
    error,
    errorStatus,
    loading,
    setData,
    reload: () => setRevision((value) => value + 1),
  }
}

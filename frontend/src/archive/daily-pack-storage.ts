const storageName = (account: string) => `dc-daily-pack:${account}`

export function savedKey(account: string) {
  try {
    return sessionStorage.getItem(storageName(account)) || ""
  } catch {
    return ""
  }
}

export function savedDay(account: string) {
  try {
    return sessionStorage.getItem(storageName(account) + ":day") || undefined
  } catch {
    return undefined
  }
}

export function saveKey(account: string, key: string, day?: string) {
  try {
    const dateKey = storageName(account) + ":day"
    if (key && day) sessionStorage.setItem(dateKey, day)
    else sessionStorage.removeItem(dateKey)
    if (key) sessionStorage.setItem(storageName(account), key)
    else sessionStorage.removeItem(storageName(account))
  } catch {
    /* Claims remain idempotent on the server when storage is blocked. */
  }
}

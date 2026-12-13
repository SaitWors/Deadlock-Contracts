import type { Module, Profile, ProfileDesign } from "./types"

export const locations = {
  eclipse: "eclipse.webp",
  uptown: "uptown_02.webp",
  park: "central_park_01.webp",
  skyline: "header_city.webp",
}

export const standard: ProfileDesign = {
  accent: "#b9deb0",
  ink: "#182520",
  cover: "eclipse",
  position: 46,
  shade: 8,
  height: "wide",
  effect: "dust",
  avatar: "steam",
  shape: "circle",
  frame: "orbit",
  font: "poster",
  layout: "right",
  gallery: "fan",
}

export function moduleOrder(profile: Profile): Module[] {
  return profile.showcase_order.length === 3
    ? ["bio", "cards", ...profile.showcase_order]
    : profile.showcase_order
}

export function uploadOf(profile: Profile, kind: "avatar" | "cover") {
  return profile[`${kind}_image`] ?? profile[`${kind}_url`]
}

export function coverSource(
  profile: Profile,
  cover = profile.appearance?.cover ?? "eclipse",
): string | undefined {
  if (cover === "plain") return
  if (cover === "card") return profile.cards?.[0]?.image_url || coverSource(profile, "eclipse")
  if (cover === "upload") return uploadOf(profile, "cover")
  return `/static/assets/city/${locations[cover]}`
}

export function avatarSource(profile: Profile) {
  switch (profile.appearance?.avatar) {
    case "upload":
      return uploadOf(profile, "avatar")
    case "card":
      return profile.cards?.[0]?.image_url
    case "initials":
      return null
    default:
      return profile.player.avatar_url
  }
}

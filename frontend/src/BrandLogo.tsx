import { useWinter } from "./winter/WinterProvider"

export default function BrandLogo() {
  const { theme } = useWinter()
  const wordmark = <img src="/static/brand/wordmark.png" alt="" width="704" height="176" />
  return theme ? <span className="winter-wordmark">{wordmark}</span> : wordmark
}

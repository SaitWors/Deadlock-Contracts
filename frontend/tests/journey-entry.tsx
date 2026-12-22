import { act } from "react"
import { createRoot } from "react-dom/client"
import Journey from "../src/journey/Journey"
import { LanguageProvider } from "../src/i18n"

export { act }
export function render(element: HTMLElement) {
  const root = createRoot(element)
  root.render(
    <LanguageProvider>
      <Journey
        player={{ id: "journey-test", display_name: "Test account", avatar_url: null }}
        csrf="test-csrf"
        profile={() => {}}
        analysis={<div>Match analysis</div>}
      />
    </LanguageProvider>,
  )
  return root
}

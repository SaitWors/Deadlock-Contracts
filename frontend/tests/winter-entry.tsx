import { act } from "react"
import { createRoot } from "react-dom/client"
import { AppearanceProvider, useAppearance } from "../src/Appearance"
import { LanguageProvider } from "../src/i18n"
import PackReveal from "../src/archive/PackReveal"
import type { Receipt } from "../src/archive/types"
import WinterEvent from "../src/winter/WinterEvent"
import { WinterProvider } from "../src/winter/WinterProvider"

function Preference() {
  const { update } = useAppearance()
  return <button onClick={() => update({ winterEffects: false })}>Disable holiday effects</button>
}

export function mount(container: HTMLElement, receipt?: Receipt) {
  const root = createRoot(container)
  root.render(
    <LanguageProvider>
      <AppearanceProvider>
        <WinterProvider>
          <Preference />
          <WinterEvent csrf="test-csrf" />
          {receipt && <PackReveal receipt={receipt} />}
        </WinterProvider>
      </AppearanceProvider>
    </LanguageProvider>,
  )
  return root
}

export { act }

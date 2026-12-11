import type { CSSProperties } from "react"
import "./winter-gift.css"

const sparks = [
  [-42, -41],
  [-28, -55],
  [-14, -46],
  [4, -61],
  [19, -46],
  [37, -37],
  [48, -22],
  [28, 1],
  [4, -31],
  [-23, -8],
  [-47, -17],
  [-5, -50],
]

export default function WinterGift() {
  return (
    <span className="winter-gift" aria-hidden="true">
      <svg viewBox="0 0 240 270" className="winter-gift-box">
        <path d="M37 217 98 248l103-44-66-25Z" fill="#090f12" opacity=".6" />
        <path d="M38 118v91l63 28v-96Z" fill="#723c3d" stroke="#351f26" strokeWidth="2" />
        <path d="M101 141v96l100-39v-96Z" fill="#324c47" stroke="#1b2826" strokeWidth="2" />
        <path d="m43 129 51 24v74l-51-23Zm66 29 85-35v70l-85 34Z" fill="none" stroke="#be9967" />
        <path
          d="m46 134 45 21v66l-45-21Zm67 25 77-31v62l-77 31Z"
          fill="none"
          stroke="#be9967"
          opacity=".4"
        />
        <path d="m63 130 14 6v91l-14-6Zm89 4 15-6v83l-15 6Z" fill="#c6a16a" />
        <path d="m67 137 1 88m88-91v81" fill="none" stroke="#f0d7a2" opacity=".65" />
        <path d="m113 186 16-5 5-15 5 10 12-4-10 12 4 8-11-3-10 10 2-12Z" fill="#d2b37d" />
        <path d="m174 172 5-2m-5 7 11-4m-69 31 16-6M48 189l9 4" stroke="#e2bb83" />
        <g className="winter-gift-lid">
          <path d="m31 115 70 35 108-43-68-34Z" fill="#53363b" stroke="#2a2428" strokeWidth="2" />
          <path d="m31 115v19l70 35v-19Z" fill="#884b49" stroke="#38292c" strokeWidth="2" />
          <path d="M101 150v19l108-43v-19Z" fill="#456256" stroke="#263631" strokeWidth="2" />
          <path d="m38 115 63 31 99-39-59-29Z" fill="none" stroke="#cead77" />
          <path d="m61 129 13 7 103-45-14-7Zm91 2 15-6-69-34-15 6Z" fill="#c6a16a" />
          <path d="m61 129v19l13 6v-18Zm91 2v19l15-6v-19Z" fill="#d2ae76" />
        </g>
        <g className="winter-gift-ribbon" stroke="#f0d7a2" strokeWidth="1.5">
          <path
            d="M120 111c-20-4-43-23-33-36 8-9 24 6 36 28 10-19 28-29 34-19 7 12-14 25-32 28Z"
            fill="#bd9865"
          />
          <path d="M122 108q-20-25-30-28m33 28q12-19 27-21" fill="none" />
          <path
            d="M124 108q-8 22-27 21l8 6q14-3 21-23 13 10 33 4l-3-6q-18 7-32-2Z"
            fill="#c5a16d"
          />
          <ellipse cx="123" cy="108" rx="8" ry="5.5" fill="#d6b983" />
        </g>
      </svg>
      <span className="winter-gift-sparks">
        {sparks.map(([x, y], index) => (
          <i
            key={`${x}:${y}`}
            style={
              {
                "--spark-x": `${x * 1.8}px`,
                "--spark-y": `${y * 2}px`,
                "--spark-delay": `${index * 14}ms`,
              } as CSSProperties
            }
          />
        ))}
      </span>
    </span>
  )
}

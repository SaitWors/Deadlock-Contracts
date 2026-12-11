import { useEffect, useState } from "react"
import { useAppearance, useReducedMotion } from "../Appearance"

const ornaments = [
  [
    [135, 125],
    [177, 154],
    [117, 200],
    [192, 230],
    [145, 280],
  ],
  [
    [155, 102],
    [116, 165],
    [148, 181],
    [169, 214],
    [99, 254],
    [191, 274],
    [129, 239],
  ],
]
const branches = [
  "M160 65Q143 93 118 114l22-2-26 20 25-2-39 18q24 2 44-7l-6 18 23-11 24 11-7-18q22 9 44 7l-40-18 25 2-26-20 22 2Q177 93 160 65Z",
  "M160 116q-25 46-67 63l29-2-36 24 28-4-42 26q34 3 68-14l-11 22 31-15 33 15-12-22q34 17 67 14l-39-26 25 4-36-24 29 2q-40-17-67-63Z",
  "M159 162q-31 60-83 82l34-3-50 29 37-3-51 26q43 5 85-16l-12 25 41-15 40 15-12-25q43 21 86 16l-51-26 37 3-50-29 34 3q-52-22-85-82Z",
]

export default function Tree({ stage }: { stage: number }) {
  const reduced = useReducedMotion()
  const { appearance } = useAppearance()
  const [seen, setSeen] = useState(stage)
  const [previous, setPrevious] = useState(stage)
  useEffect(() => {
    if (stage !== seen) {
      setPrevious(seen)
      setSeen(stage)
    }
  }, [stage, seen])
  const layer = (level: number) => ({
    className: "winter-tree-layer",
    "data-new": !reduced && appearance.winterEffects && stage > previous && level > previous,
  })
  return (
    <svg className="winter-tree" viewBox="0 0 320 370" aria-hidden="true">
      <path d="M25 330V158C25 84 78 28 160 28s135 56 135 130v172" fill="none" stroke="#698088" />
      <path d="M36 327V157c0-69 49-118 124-118s124 49 124 118v170" fill="none" stroke="#394e58" />
      <circle cx="160" cy="116" r="68" fill="#b4ccd3" opacity=".10" />
      <g fill="#283a45" stroke="#405460" strokeWidth="1">
        <path d="M27 318V232h18v-22h30v-17h11v37h22v86M211 317v-71h20v-30h14v-20h7v20h28v17h14v86" />
        <path d="M34 245h41m-36 12h25m-29 13h38m153-10h59m-51 12h41m-26 12h34" />
      </g>
      <path d="M26 327q63-27 134-13 72-13 135 11l-20 22H47Z" fill="#a2bcc3" opacity=".48" />
      <path
        d="M36 329q61-17 124-8 65-10 124 7M57 340q67-9 111-2l56-3"
        fill="none"
        stroke="#c3d7da"
        opacity=".6"
      />
      <path d="M150 274h19v50h-19z" fill="#745740" />
      {[...branches].reverse().map((branch, index) => (
        <path
          key={branch}
          d={branch}
          fill={["#29443d", "#34564b", "#436457"][index]}
          stroke="#142b2b"
          strokeWidth="1.5"
        />
      ))}
      <g fill="none" strokeLinecap="round" strokeLinejoin="round">
        <path
          d="M160 71q-15 22-34 34m38-28q8 17 25 29m-65 41-17 3m71-9 28 8M118 165l-18 10m91-10 22 13M104 234l-21 7m109-19 26 15m-111 34-26 12m75 7 12-6m57-15 18 10"
          stroke="#c8dce2"
          strokeWidth="4"
          opacity=".85"
        />
        <path
          d="M144 152l15-9 18 9m-29 47 13-9 12 9m-39 54 21-10 22 10m-43 21 24-9 25 10"
          stroke="#638579"
          opacity=".7"
        />
      </g>
      {ornaments.map(
        (row, index) =>
          stage > index && (
            <g key={index} {...layer(index + 1)}>
              {row.map(([x, y], i) => (
                <g key={x}>
                  <path d={`M${x} ${y - 7}v4`} stroke="#e0b577" />
                  <circle
                    cx={x}
                    cy={y}
                    r={i % 3 === 0 ? 5 : 4}
                    fill={i % 2 === 0 ? "#a4544a" : "#c5a06b"}
                    stroke="#e1c48f"
                    strokeWidth=".6"
                  />
                  <circle cx={x - 1} cy={y - 1} r="1.2" fill="#f1dbaf" />
                </g>
              ))}
            </g>
          ),
      )}
      {stage >= 3 && (
        <g {...layer(3)} fill="#f9deaa" stroke="#b18654">
          <path
            d="M127 141q27 23 65 16m-88 30q53 30 112 19M78 247q72 34 166 24"
            fill="none"
            strokeWidth="1.4"
          />
          {[
            [137, 148],
            [152, 155],
            [173, 159],
            [111, 191],
            [134, 200],
            [161, 206],
            [190, 208],
            [88, 252],
            [112, 260],
            [151, 270],
            [186, 273],
            [226, 273],
          ].map(([x, y]) => (
            <circle key={x} cx={x} cy={y} r="2.7" />
          ))}
        </g>
      )}
      {stage >= 4 && (
        <g {...layer(4)} stroke="#b9925f" strokeWidth="1">
          <path d="M103 305h34v27h-34z" fill="#77413d" />
          <path d="M117 304h5v28h-5zM100 302h40v6h-40z" fill="#ccad76" />
          <path d="M181 296h38v35h-38z" fill="#334e57" />
          <path d="M197 293h5v38h-5zM179 293h42v6h-42z" fill="#b9925f" />
        </g>
      )}
      {stage >= 5 && (
        <g {...layer(5)} stroke="#e0bf79" strokeWidth="1.4">
          <path d="M138 313h46v25h-46z" fill="#3b5848" />
          <path d="M157 308h7v30h-7zM136 308h50v6h-50z" fill="#bc965d" />
          <path d="M153 307q-7-12 2-10l6 10 5-10q10-2 2 10Z" fill="#c6a16a" />
        </g>
      )}
      {stage >= 6 && (
        <g {...layer(6)} fill="#eed291">
          <path d="m60 180 2 5 6 2-6 2-2 6-2-6-5-2 5-2Zm200 36 2 5 6 2-6 2-2 6-2-6-5-2 5-2ZM230 135l2 5 6 2-6 2-2 6-2-6-5-2 5-2Z" />
          <circle cx="53" cy="316" r="3" />
          <circle cx="267" cy="311" r="3" />
        </g>
      )}
      {stage >= 7 && (
        <g {...layer(7)}>
          <circle cx="160" cy="65" r="26" fill="#c6a16a" opacity=".17" />
          <path
            d="m160 42 5 15 15 1-12 10 4 15-12-9-13 9 4-15-12-10 16-1Z"
            fill="#f4d395"
            stroke="#e7b670"
            strokeWidth="1.5"
          />
        </g>
      )}
      <path d="M31 346h258m-207 9h156" stroke="#7b9196" strokeWidth="1" />
    </svg>
  )
}

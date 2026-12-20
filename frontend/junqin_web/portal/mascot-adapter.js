// Replace the default export to change the companion without changing chat or focus handling.
export class MascotAdapter {
  mount(host) { throw new Error('Implement mount(host)') }
  setMood(mood) {}
  startTalk() {}
  stopTalk() {}
  destroy() {}
}

// Mirror the right shoulder so both wings pivot around the same local joint.
const wing = `<g class="owl-wing">
  <path d="M34 62C14 57 3 77 7 105Q12 105 17 99L16 108Q28 105 35 85Z" fill="url(#quill)"/>
  <path d="M10 99Q11 81 24 72M19 98L27 80" stroke="#d5b88e" stroke-width="2"/>
  <path d="M32 62Q10 56 7 88L17 82L16 91Q32 84 34 72Z" fill="url(#down)"/>
  <path d="M12 78L19 73L19 78L26 73" stroke="#946843" stroke-width="3" fill="none"/>
</g>`

const owl = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120"
  class="reading-owl" aria-hidden="true" stroke="#684833" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round">
  <defs>
    <radialGradient id="down" cx=".47" cy=".27" r=".76">
      <stop stop-color="#fffef7"/><stop offset=".65" stop-color="#f7e8ce"/><stop offset="1" stop-color="#bb9169"/>
    </radialGradient>
    <linearGradient id="quill" x2=".24" y2="1">
      <stop stop-color="#d5b48e"/><stop offset=".56" stop-color="#9e7553"/><stop offset="1" stop-color="#583d30"/>
    </linearGradient>
    <linearGradient id="gold" x2=".3" y2="1">
      <stop stop-color="#fff0a8"/><stop offset=".31" stop-color="#c39039"/>
      <stop offset=".69" stop-color="#825422"/><stop offset="1" stop-color="#f4cd71"/>
    </linearGradient>
    <linearGradient id="silk" x2=".8" y2=".45">
      <stop stop-color="#0c332b"/><stop offset=".5" stop-color="#2a6550"/><stop offset="1" stop-color="#123f36"/>
    </linearGradient>
  </defs>
  <g class="owl-body">
    <path d="M26 66Q12 112 54 114H66Q108 112 94 66Z" fill="url(#down)"/>
    ${wing}<g transform="translate(120 0) scale(-1 1)">${wing}</g>
    <g fill="url(#silk)" stroke="#0c3029">
      <path d="M79 70L101 87L91 86L89 95L73 76Z"/>
      <path d="M25 59Q22 69 29 75Q60 91 90 74Q97 70 94 58Z"/>
      <path d="M30 70Q57 83 91 69" fill="none" stroke="#bb9958" stroke-width="2.5"/>
    </g>
    <g class="owl-head">
      <path d="M17 29Q13 21 15 8L34 14Q60 0 86 14L105 8Q107 21 103 29
        C119 62 89 74 60 74C31 74 1 62 17 29Z" fill="url(#down)"/>
      <path d="M18 15Q19 30 28 32Q14 61 60 70Q106 61 92 32Q101 30 102 15
        Q89 22 80 19Q70 18 60 30Q50 18 40 19Q31 22 18 15Z" fill="#fffdf2" stroke="#dcc4a6"/>
      <path d="M25 16L33 19L30 22ZM95 16L87 19L90 22Z" fill="#997153" stroke="none"/>
      <path d="M45 14L50 17L53 14M56 11L60 14L64 11M67 14L70 17L75 14M56 20L60 23L64 20"
        fill="none" stroke="#bd9974" stroke-width="2.3"/>
      <g class="owl-eyes">
        <g fill="#30201a" stroke="#986128" stroke-width="3">
          <circle cx="40" cy="43" r="10.5"/><circle cx="80" cy="43" r="10.5"/>
        </g>
        <g fill="#fffdf2" stroke="none">
          <circle cx="37" cy="39" r="3.3"/><circle cx="77" cy="39" r="3.3"/>
          <circle cx="44" cy="47" r="1.5"/><circle cx="84" cy="47" r="1.5"/>
        </g>
      </g>
      <path class="owl-smile" d="M31 46Q40 32 49 46M71 46Q80 32 89 46" fill="none" stroke="#392721" stroke-width="4.5"/>
      <path class="owl-blush" d="M28 54L36 55M84 55L92 54" stroke="#cc715c" stroke-width="6" opacity=".72"/>
      <path class="owl-beak" d="M53 54Q60 48 67 54L60 64Z" fill="url(#gold)"/>
      <g fill="none">
        <path d="M15 39L22 41M56 43Q60 39 64 43M98 41L105 39" stroke-width="4"/>
        <g stroke-width="5">
          <circle cx="39" cy="43" r="17"/><circle cx="81" cy="43" r="17"/>
        </g>
        <g stroke="url(#gold)" stroke-width="3">
          <circle cx="39" cy="43" r="17"/><circle cx="81" cy="43" r="17"/>
        </g>
      </g>
    </g>
    <g transform="rotate(-5 60 95)">
      <rect x="30" y="81" width="60" height="32" rx="3" fill="#ecce9b"/>
      <path d="M31 112L59 91L89 112" fill="#f5e1b7" stroke="#b38d5c"/>
      <path d="M30 82L60 101L90 82Z" fill="#fff7dc" stroke="#9e7847"/>
      <circle cx="60" cy="98" r="8.7" fill="#A23D2C" stroke="#702617"/>
      <circle cx="60" cy="98" r="6" fill="none" stroke="#da7952"/>
      <path d="M60 93Q60 98 65 98Q60 98 60 103Q60 98 55 98Q60 98 60 93" fill="#f2cd90" stroke="none"/>
    </g>
    <path d="M24 91Q38 88 38 101Q30 106 22 100M96 87Q82 84 82 97Q90 102 98 96" fill="url(#down)"/>
  </g>
</svg>`

let instance = 0
export default class MessengerOwl extends MascotAdapter {
  mount(host) {
    // The dock and the dialog each need their own SVG paint servers.
    const prefix = 'owl-' + ++instance + '-'
    const svg = owl.replaceAll('id="', 'id="' + prefix).replaceAll('url(#', 'url(#' + prefix)
    const doc = new DOMParser().parseFromString(svg, 'image/svg+xml')
    this.svg = document.importNode(doc.documentElement, true)
    host.append(this.svg)
  }

  setMood(mood) {
    this.svg.dataset.mood = mood
  }

  startTalk() {
    this.setMood('talking')
  }

  stopTalk() {
    this.setMood('idle')
  }

  destroy() {
    this.svg.remove()
  }
}

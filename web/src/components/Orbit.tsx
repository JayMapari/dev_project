// An elliptical section of the globe for each floating disc.
export default function Orbit() {
  const bands = Array.from({ length: 25 }, (_, i) => {
    const h = 12 - i
    const radius = Math.sqrt(114 ** 2 - (h * 8.96) ** 2)
    return { h, x: radius, y: radius * .265, z: h * 8.72 }
  })
  return <svg className="orbit" viewBox="0 0 408 310" fill="none" aria-hidden="true">
    <defs>
      <linearGradient id="edge">
        <stop stopColor="#0a101c"/><stop offset=".10" stopColor="#424e5d"/>
        <stop offset=".26" stopColor="#7d8994"/><stop offset=".38" stopColor="#35404e"/>
        <stop offset=".61" stopColor="#161f2b"/><stop offset=".92" stopColor="#070c14"/><stop offset="1" stopColor="#3d4350"/>
      </linearGradient>
      <linearGradient id="face" x2=".27" y2="1">
        <stop stopColor="#9eabba"/><stop offset=".42" stopColor="#404c60"/><stop offset="1" stopColor="#0a101b"/>
      </linearGradient>
      <linearGradient id="heat">
        <stop stopColor="#ff4700"/><stop offset=".23" stopColor="#ff965b"/><stop offset=".43" stopColor="#ffedbc"/>
        <stop offset=".65" stopColor="#ff7c24"/><stop offset=".87" stopColor="#ff4306"/><stop offset="1" stopColor="#bd2b0b"/>
      </linearGradient>
      <radialGradient id="ember" cx=".32" cy=".25" r=".78">
        <stop stopColor="#ffc495"/><stop offset=".4" stopColor="#ff782c"/><stop offset=".85" stopColor="#f74408"/><stop offset="1" stopColor="#c83206"/>
      </radialGradient>
      <radialGradient id="shade" cx=".33" cy=".23" r=".78">
        <stop stopColor="#c1c5cd"/><stop offset=".35" stopColor="#5e6a7f"/><stop offset="1" stopColor="#101622"/>
      </radialGradient>
      <filter id="soft" x="-80%" y="-200%" width="260%" height="500%"><feGaussianBlur stdDeviation="8"/></filter>
      <filter id="blur" x="-80%" y="-300%" width="260%" height="700%"><feGaussianBlur stdDeviation="4"/></filter>
    </defs>
    <ellipse cx="212" cy="290" rx="89" ry="7" fill="#212735" opacity=".19" filter="url(#soft)"/>
    <g className="globe">
      <g transform="translate(211 146)">
        <g transform="rotate(-28)" stroke="currentColor" opacity=".5" strokeWidth=".75">
          <ellipse rx="203" ry="59"/><ellipse rx="184" ry="50" strokeDasharray="1 4" />
        </g>
        <g transform="rotate(23)">
          {bands.map(({h,x,y,z}) => {
            const hot = Math.abs(h) < 2
            const rim = `M${-x} ${z}a${x} ${y} 0 0 0 ${2*x} 0v6a${x} ${y} 0 0 1 ${-2*x} 0Z`
            return <g key={h}>
              <ellipse cx="0" cy={z+4} rx={x-.5} ry={y+1} fill={hot ? '#ff500a' : '#060b13'}/>
              <path d={rim} fill={hot ? 'url(#heat)' : 'url(#edge)'}/>
              <ellipse cx="0" cy={z} rx={x} ry={y} fill={hot ? '#ff5c13' : 'url(#face)'}
                stroke={hot ? '#ffb171' : '#adb9c5'} strokeOpacity={hot ? .9 : .32} strokeWidth=".64"/>
              {h === 1 && <path d={rim} stroke="#ff580c" strokeWidth="16" opacity=".85" filter="url(#soft)"/>}
              {h === -1 && <path d={rim} stroke="#ff5106" strokeWidth="6" opacity=".85" filter="url(#blur)"/>}
            </g>
          })}
        </g>
        <g transform="rotate(-28)">
          <path d="M-203 0A203 59 0 0 0 203 0" stroke="#fc6226" strokeWidth="1.35"/>
          <circle cx="-159" cy="36.7" r="11" fill="url(#ember)"/>
          <circle cx="175" cy="30" r="5" fill="url(#shade)"/>
        </g>
        <circle cx="-136" cy="-67" r="6" fill="url(#shade)"/>
        <circle cx="137" cy="69" r="3" fill="url(#ember)"/>
      </g>
    </g>
  </svg>
}

import { useState, type FormEvent, type ReactNode } from 'react'
import { useMutation } from '@tanstack/react-query'
import { BookOpenCheck, Eye, EyeOff, LoaderCircle, Moon, SearchCheck, Sparkles, Sun } from 'lucide-react'
import { api } from '@/api'
import { emailError, nameError, passwordChecks, passwordReady } from '@/lib/password'
import { Button } from './ui/button'

interface ShellProps {
  dark: boolean
  setDark: (value: boolean) => void
  kicker: string
  title: ReactNode
  copy: string
  children: ReactNode
}

export function AuthShell({ dark, setDark, kicker, title, copy, children }: ShellProps) {
  return <div className="auth-page">
    <header className="auth-top">
      <a className="auth-brand" href="#/"><img src="/folio.svg" alt="" width="32" height="32" />Folio</a>
      <span className="auth-nav-note">A more thoughtful research space</span>
      <Button variant="ghost" size="icon" className="text-muted-foreground hover:text-foreground"
        aria-label={dark ? 'Use light theme' : 'Use dark theme'} onClick={() => setDark(!dark)}>
        {dark ? <Sun size={19}/> : <Moon size={19}/>}
      </Button>
    </header>
    <main className="auth-stage">
      <section className="auth-story" aria-labelledby="auth-heading">
        <p className="auth-kicker"><span className="star" aria-hidden="true">✳</span>{kicker}</p>
        <h1 id="auth-heading">{title}</h1>
        <p className="auth-copy">{copy}</p>
        <div className="auth-scene" aria-hidden="true">
          <div className="auth-scene-glow" />
          <div className="auth-orbit auth-orbit-one" />
          <div className="auth-orbit auth-orbit-two" />
          <div className="auth-orbit-mark"><Sparkles size={19}/></div>
          <div className="auth-note auth-note-main">
            <span className="auth-note-icon"><SearchCheck size={17}/></span>
            <span><strong>Every answer has a source</strong><small>Evidence you can follow.</small></span>
          </div>
          <div className="auth-note auth-note-side">
            <span className="auth-note-icon auth-note-icon-lilac"><BookOpenCheck size={17}/></span>
            <span><strong>Ideas, in perspective</strong><small>Clear, cited, collected.</small></span>
          </div>
          <div className="auth-scene-caption"><span />Thoughtful research starts here</div>
        </div>
      </section>
      <section className="auth-form-wrap" aria-label={kicker}>
        {children}
        <p className="auth-footnote">A calm place for your next good question.</p>
      </section>
    </main>
  </div>
}

function Field({ id, label, error, children }: { id: string; label: string; error?: string; children: ReactNode }) {
  return <div className="auth-field">
    <label htmlFor={id}>{label}</label>
    {children}
    {error ? <p id={id + '-error'} className="field-error" role="alert">{error}</p> : null}
  </div>
}

function PasswordInput({ id, value, onChange, error, autoComplete, onBlur, disabled }: {
  id: string; value: string; onChange: (value: string) => void; error?: string
  autoComplete: string; onBlur?: () => void; disabled?: boolean
}) {
  const [visible, setVisible] = useState(false)
  return <Field id={id} label={id === 'password' || id === 'new-password' ? 'Password' : 'Confirm password'} error={error}>
    <div className="password-wrap">
      <input id={id} className="auth-input" type={visible ? 'text' : 'password'} value={value} disabled={disabled}
        autoComplete={autoComplete} maxLength={128} onChange={e => onChange(e.target.value)} onBlur={onBlur}
        aria-invalid={!!error} aria-describedby={error ? id + '-error' : undefined}/>
      <button type="button" className="visibility" onClick={() => setVisible(!visible)}
        aria-label={visible ? 'Hide password' : 'Show password'} aria-pressed={visible}>
        {visible ? <EyeOff size={18}/> : <Eye size={18}/>}
      </button>
    </div>
  </Field>
}

interface AuthProps {
  dark: boolean
  setDark: (value: boolean) => void
  onSuccess: () => void | Promise<void>
}

export function LoginPage({ dark, setDark, onSuccess }: AuthProps) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [touched, setTouched] = useState<Record<string, boolean>>({})
  const errors = {
    email: touched.email || touched.submit ? emailError(email) : '',
    password: touched.password || touched.submit ? (password ? '' : 'Enter your password.') : '',
  }
  const login = useMutation({
    mutationFn: () => api.login(email.trim(), password),
    onSuccess,
  })
  function submit(e: FormEvent) {
    e.preventDefault()
    setTouched({ email: true, password: true, submit: true })
    if (emailError(email) || !password) return
    login.mutate()
  }
  const busy = login.isPending
  return <AuthShell dark={dark} setDark={setDark} kicker="Research workspace"
    title={<>A clearer mind<br/><em>for a brighter idea.</em></>}
    copy="Bring your biggest questions to a research space that keeps every source in view.">
    <form className="auth-card" onSubmit={submit} noValidate>
      <h2>Sign in</h2>
      {login.isError && <p className="error-box auth-alert" role="alert">{login.error.message}</p>}
      <Field id="email" label="Email" error={errors.email}>
        <input id="email" className="auth-input" type="email" autoComplete="email" inputMode="email" maxLength={254}
          value={email} disabled={busy} onBlur={() => setTouched(t => ({...t, email: true}))}
          onChange={e => setEmail(e.target.value)} aria-invalid={!!errors.email}
          aria-describedby={errors.email ? 'email-error' : undefined}/>
      </Field>
      <PasswordInput id="password" value={password} autoComplete="current-password" error={errors.password}
        disabled={busy} onChange={setPassword} onBlur={() => setTouched(t => ({...t, password: true}))}/>
      <Button type="submit" variant="accent" className="auth-submit" disabled={busy}>
        {busy ? <LoaderCircle className="animate-spin" size={18}/> : null}
        {busy ? 'Signing in…' : 'Sign in'}
      </Button>
      <p className="auth-switch">New to Folio? <a href="#/register">Create an account</a></p>
    </form>
  </AuthShell>
}

export function RegisterPage({ dark, setDark, onSuccess }: AuthProps) {
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirm, setConfirm] = useState('')
  const [touched, setTouched] = useState<Record<string, boolean>>({})
  const checks = passwordChecks(password)
  const match = confirm.length > 0 && confirm === password
  const errors = {
    name: touched.name || touched.submit ? nameError(name) : '',
    email: touched.email || touched.submit ? emailError(email) : '',
    password: touched.password || touched.submit ? (passwordReady(password) ? '' : 'Choose a password that meets the requirements.') : '',
    confirm: touched.confirm || touched.submit ? (match ? '' : 'Passwords do not match.') : '',
  }
  const register = useMutation({
    mutationFn: () => api.register(name.trim(), email.trim(), password),
    onSuccess,
  })
  function submit(e: FormEvent) {
    e.preventDefault()
    setTouched({ name: true, email: true, password: true, confirm: true, submit: true })
    if (nameError(name) || emailError(email) || !passwordReady(password) || password !== confirm) return
    register.mutate()
  }
  const busy = register.isPending
  return <AuthShell dark={dark} setDark={setDark} kicker="Create account"
    title={<>Make room for<br/><em>better questions.</em></>}
    copy="Create your Folio account and give every idea a thoughtful place to grow.">
    <form className="auth-card" onSubmit={submit} noValidate>
      <h2>Create account</h2>
      {register.isError && <p className="error-box auth-alert" role="alert">{register.error.message}</p>}
      <Field id="full-name" label="Full name" error={errors.name}>
        <input id="full-name" className="auth-input" autoComplete="name" maxLength={80} value={name} disabled={busy}
          onBlur={() => setTouched(t => ({...t, name: true}))} onChange={e => setName(e.target.value)}
          aria-invalid={!!errors.name} aria-describedby={errors.name ? 'full-name-error' : undefined}/>
      </Field>
      <Field id="email" label="Email" error={errors.email}>
        <input id="email" className="auth-input" type="email" autoComplete="email" inputMode="email" maxLength={254}
          value={email} disabled={busy} onBlur={() => setTouched(t => ({...t, email: true}))}
          onChange={e => setEmail(e.target.value)} aria-invalid={!!errors.email}
          aria-describedby={errors.email ? 'email-error' : undefined}/>
      </Field>
      <PasswordInput id="new-password" value={password} autoComplete="new-password" error={errors.password}
        disabled={busy} onChange={setPassword} onBlur={() => setTouched(t => ({...t, password: true}))}/>
      <ul className="password-reqs" aria-live="polite">
        <li className={checks.length ? 'met' : ''}>8 or more characters</li>
        <li className={checks.letter ? 'met' : ''}>At least one letter</li>
        <li className={checks.number ? 'met' : ''}>At least one number</li>
        <li className={match ? 'met' : ''}>Passwords match</li>
      </ul>
      <PasswordInput id="confirm-password" value={confirm} autoComplete="new-password" error={errors.confirm}
        disabled={busy} onChange={setConfirm} onBlur={() => setTouched(t => ({...t, confirm: true}))}/>
      <Button type="submit" variant="accent" className="auth-submit" disabled={busy}>
        {busy ? <LoaderCircle className="animate-spin" size={18}/> : null}
        {busy ? 'Creating account…' : 'Create account'}
      </Button>
      <p className="auth-switch">Already have an account? <a href="#/login">Sign in</a></p>
    </form>
  </AuthShell>
}

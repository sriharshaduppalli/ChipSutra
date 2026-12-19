import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "@/context/AuthContext";
import { api } from "@/lib/api";
import { toast } from "sonner";
import useGoogleAuth from "@/hooks/useGoogleAuth";

export default function Login() {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialResetToken = searchParams.get("reset_token") || "";
  const [mode, setMode] = useState(initialResetToken ? "reset" : "login"); // login | forgot | reset
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [resetToken, setResetToken] = useState(initialResetToken);
  const [newPassword, setNewPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const { login } = useAuth();
  const nav = useNavigate();
  const google = useGoogleAuth();

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await login(email, password);
      toast.success("Signed in");
      nav("/app");
    } catch (err) {
      const detail = err.response?.data?.detail;
      if (detail) toast.error(typeof detail === "string" ? detail : "Login failed");
      else if (err.code === "ECONNABORTED" || /timeout/i.test(err.message || "")) {
        toast.error("Login timed out — API cannot reach MongoDB Atlas. Whitelist your IP in Atlas Network Access, then retry.");
      } else if (!err.response) {
        toast.error("Cannot reach API (network). Is the backend running on the URL in REACT_APP_BACKEND_URL?");
      } else {
        toast.error("Login failed");
      }
    } finally {
      setBusy(false);
    }
  };

  const submitForgot = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      const { data } = await api.post("/auth/forgot-password", { email });
      toast.success(data?.message || "If an account exists, reset instructions were sent.");
      setMode("reset");
    } catch (err) {
      toast.error(err.response?.data?.detail || "Could not request password reset");
    } finally {
      setBusy(false);
    }
  };

  const submitReset = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      const { data } = await api.post("/auth/reset-password", {
        token: resetToken,
        new_password: newPassword,
      });
      toast.success(data?.message || "Password updated. Sign in with your new password.");
      setSearchParams({});
      setResetToken("");
      setNewPassword("");
      setMode("login");
    } catch (err) {
      toast.error(err.response?.data?.detail || "Invalid or expired reset token");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen grid-bg flex items-center justify-center p-6">
      <div className="w-full max-w-md card-surface p-8 relative">
        <div className="absolute top-0 left-0 right-0 h-px bg-emerald-500"></div>
        <Link to="/" className="font-mono text-xs uppercase tracking-widest text-slate-400 hover:text-emerald-400" data-testid="back-home">← chipsutra</Link>

        {mode === "login" && (
          <>
            <h1 className="font-display text-3xl font-bold mt-6 mb-2">Sign in</h1>
            <p className="font-mono text-xs text-slate-400 mb-6">Access your verification workspace.</p>

            {google.enabled && (
              <>
                <button type="button" onClick={google.onClick} className="w-full border border-[#1E293B] bg-[#0B0E14] hover:border-emerald-500/50 py-2.5 font-mono text-sm text-slate-200 inline-flex items-center justify-center gap-2 mb-4" data-testid="google-signin">
                  <svg width="16" height="16" viewBox="0 0 48 48"><path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3c-1.6 4.7-6.1 8-11.3 8-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.1 8 3l5.7-5.7C33.6 6.1 29 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z"/><path fill="#FF3D00" d="M6.3 14.7l6.6 4.8C14.6 15.1 18.9 12 24 12c3.1 0 5.9 1.1 8 3l5.7-5.7C33.6 6.1 29 4 24 4 16.3 4 9.6 8.3 6.3 14.7z"/><path fill="#4CAF50" d="M24 44c5 0 9.5-1.9 12.9-5.1l-6-5.1C29.1 35.3 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-7.9l-6.6 5.1C9.4 39.5 16.2 44 24 44z"/><path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.3-2.2 4.3-4.1 5.8l6 5.1C40.5 35.8 44 30.5 44 24c0-1.3-.1-2.4-.4-3.5z"/></svg>
                  Continue with Google
                </button>
                <div className="flex items-center gap-3 mb-4">
                  <div className="flex-1 h-px bg-[#1E293B]"></div>
                  <span className="font-mono text-[10px] text-slate-500 uppercase">or</span>
                  <div className="flex-1 h-px bg-[#1E293B]"></div>
                </div>
              </>
            )}

            <form onSubmit={submit} className="space-y-4">
              <input type="email" required placeholder="email" value={email} onChange={e => setEmail(e.target.value)} className="w-full bg-[#0B0E14] border border-[#1E293B] px-3 py-2.5 text-sm font-mono focus:outline-none focus:border-emerald-500" data-testid="login-email" />
              <input type="password" required placeholder="password" value={password} onChange={e => setPassword(e.target.value)} className="w-full bg-[#0B0E14] border border-[#1E293B] px-3 py-2.5 text-sm font-mono focus:outline-none focus:border-emerald-500" data-testid="login-password" />
              <div className="flex justify-end">
                <button type="button" onClick={() => setMode("forgot")} className="font-mono text-[11px] text-slate-400 hover:text-emerald-400" data-testid="forgot-password-link">
                  Forgot password?
                </button>
              </div>
              <button disabled={busy} className="btn-neon w-full" data-testid="login-submit">{busy ? "Signing in..." : "Sign In →"}</button>
            </form>
            <div className="mt-6 text-xs font-mono text-slate-400 text-center">
              No account? <Link to="/signup" className="text-emerald-400 hover:underline" data-testid="link-signup">Create workspace</Link>
            </div>
          </>
        )}

        {mode === "forgot" && (
          <>
            <h1 className="font-display text-3xl font-bold mt-6 mb-2">Reset password</h1>
            <p className="font-mono text-xs text-slate-400 mb-6">Enter your email to receive a 30-minute one-time reset token.</p>
            <form onSubmit={submitForgot} className="space-y-4">
              <input type="email" required placeholder="email" value={email} onChange={e => setEmail(e.target.value)} className="w-full bg-[#0B0E14] border border-[#1E293B] px-3 py-2.5 text-sm font-mono focus:outline-none focus:border-emerald-500" data-testid="forgot-email" />
              <button disabled={busy} className="btn-neon w-full" data-testid="forgot-submit">{busy ? "Sending..." : "Send Reset Token →"}</button>
            </form>
            <div className="mt-6 flex justify-between text-xs font-mono text-slate-400">
              <button type="button" onClick={() => setMode("login")} className="hover:text-emerald-400">← Back to sign in</button>
              <button type="button" onClick={() => setMode("reset")} className="hover:text-emerald-400">Have a token?</button>
            </div>
          </>
        )}

        {mode === "reset" && (
          <>
            <h1 className="font-display text-3xl font-bold mt-6 mb-2">Set new password</h1>
            <p className="font-mono text-xs text-slate-400 mb-6">Paste your reset token and choose a new password (min 8 chars). Active sessions will be revoked.</p>
            <form onSubmit={submitReset} className="space-y-4">
              <input required placeholder="reset token" value={resetToken} onChange={e => setResetToken(e.target.value)} className="w-full bg-[#0B0E14] border border-[#1E293B] px-3 py-2.5 text-sm font-mono focus:outline-none focus:border-emerald-500" data-testid="reset-token" />
              <input type="password" required minLength={8} placeholder="new password (min 8 chars)" value={newPassword} onChange={e => setNewPassword(e.target.value)} className="w-full bg-[#0B0E14] border border-[#1E293B] px-3 py-2.5 text-sm font-mono focus:outline-none focus:border-emerald-500" data-testid="reset-new-password" />
              <button disabled={busy} className="btn-neon w-full" data-testid="reset-submit">{busy ? "Updating..." : "Update Password →"}</button>
            </form>
            <div className="mt-6 text-xs font-mono text-slate-400 text-center">
              <button type="button" onClick={() => setMode("login")} className="hover:text-emerald-400">← Back to sign in</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

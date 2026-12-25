import { type FormEvent, useState } from "react";
import { message, post } from "../api";
import type { Actor } from "../types";
import { Button, Notice } from "./ui";

const FIELD =
  "w-full rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-zinc-100 placeholder:text-zinc-500";

export function SignIn({ onSignIn }: { onSignIn: (user: Actor) => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError("");
    try {
      const { access_token, user } = await post<{
        access_token: string;
        user: Omit<Actor, "token">;
      }>("/api/auth/login", undefined, {
        email: form.get("email"),
        password: form.get("password"),
      });
      onSignIn({ ...user, token: access_token });
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  };

  return (
    <div className="grid h-full place-items-center p-4">
      <form onSubmit={submit} className="card w-full max-w-sm space-y-4 p-6">
        <h1 className="flex items-center gap-2 text-lg font-semibold text-white">
          <img src="/favicon.svg" alt="" className="size-6" />
          Sign in to Tomato Live
        </h1>
        <label className="block space-y-1">
          <span className="text-zinc-400">Email</span>
          <input name="email" type="email" autoComplete="username" required className={FIELD} />
        </label>
        <label className="block space-y-1">
          <span className="text-zinc-400">Password</span>
          <input
            name="password"
            type="password"
            autoComplete="current-password"
            required
            className={FIELD}
          />
        </label>
        {error && <Notice tone="tomato">{error}</Notice>}
        <Button primary type="submit" disabled={busy} className="w-full">
          {busy ? "Signing in" : "Sign in"}
        </Button>
      </form>
    </div>
  );
}

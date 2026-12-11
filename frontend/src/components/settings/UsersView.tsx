'use client';

import { useState, type FormEvent } from 'react';

import { api, describeApiError, fieldErrorsByName } from '@/lib/api';
import { formatDateTime, USER_STATUS_LABELS, USER_STATUS_TONES } from '@/lib/format';
import { useApiResource } from '@/lib/hooks';
import { businessUnitName, PERMISSIONS } from '@/lib/permissions';
import { useMe, useSession } from '@/lib/session';
import type { RoleDefinition, RoleGrant, ScopeType, User } from '@/lib/types';

import {
  buttonClass,
  Chip,
  EmptyState,
  ErrorBanner,
  FieldHint,
  Forbidden,
  inputClass,
  labelClass,
  LoadingState,
  PageHeader,
  Panel,
  SuccessBanner,
} from '../ui';

type Feedback = { kind: 'error'; error: unknown } | { kind: 'success'; message: string } | null;

function FeedbackBanner({ feedback }: { feedback: Feedback }) {
  if (!feedback) {
    return null;
  }
  return feedback.kind === 'error' ? (
    <ErrorBanner message={describeApiError(feedback.error)} />
  ) : (
    <SuccessBanner message={feedback.message} />
  );
}

function InviteUserForm({ onInvited }: { onInvited: () => void }) {
  const [email, setEmail] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<Feedback>(null);
  const fieldErrors = feedback?.kind === 'error' ? fieldErrorsByName(feedback.error) : {};

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setFeedback(null);
    try {
      await api.post<User>('/api/v1/users', { email, display_name: displayName });
      setEmail('');
      setDisplayName('');
      setFeedback({ kind: 'success', message: 'Undangan dibuat. Pengguna dapat masuk setelah diberi role.' });
      onInvited();
    } catch (error) {
      setFeedback({ kind: 'error', error });
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Panel title="Undang pengguna" titleId="invite-heading">
      <form className="grid gap-4 md:grid-cols-3" onSubmit={submit} noValidate>
        <div>
          <label htmlFor="invite-email" className={labelClass}>
            Email
          </label>
          <input
            id="invite-email"
            type="email"
            className={inputClass}
            value={email}
            maxLength={320}
            onChange={(event) => setEmail(event.target.value)}
            aria-describedby={fieldErrors.email ? 'invite-email-error' : undefined}
          />
          <FieldHint id="invite-email-error" error={fieldErrors.email ? 'Email tidak valid.' : undefined} />
        </div>
        <div>
          <label htmlFor="invite-name" className={labelClass}>
            Nama tampilan
          </label>
          <input
            id="invite-name"
            className={inputClass}
            value={displayName}
            maxLength={160}
            onChange={(event) => setDisplayName(event.target.value)}
            aria-describedby={fieldErrors.display_name ? 'invite-name-error' : undefined}
          />
          <FieldHint id="invite-name-error" error={fieldErrors.display_name ? 'Nama tidak valid.' : undefined} />
        </div>
        <div className="flex items-end">
          <button
            type="submit"
            className={buttonClass.primary}
            disabled={submitting || !email.trim() || !displayName.trim()}
          >
            {submitting ? 'Menyimpan…' : 'Undang'}
          </button>
        </div>
        <div className="md:col-span-3">
          <FeedbackBanner feedback={feedback} />
        </div>
      </form>
    </Panel>
  );
}

function GrantRoleForm({
  user,
  roles,
  onDone,
}: {
  user: User;
  roles: RoleDefinition[];
  onDone: (feedback: Feedback) => void;
}) {
  const me = useMe();
  const { hasGlobal } = useSession();
  const canAssignPrivileged = hasGlobal(PERMISSIONS.rolesAssignPrivileged);
  // Privileged roles (those requiring MFA) are only offered to holders of roles.assign_privileged;
  // the API enforces the same rule regardless of what is shown here.
  const assignable = roles.filter((role) => canAssignPrivileged || !role.requires_mfa);
  const [roleCode, setRoleCode] = useState(assignable[0]?.code ?? '');
  const [scopeType, setScopeType] = useState<ScopeType>('BUSINESS_UNIT');
  const [businessUnitId, setBusinessUnitId] = useState(me.business_units[0]?.id ?? '');
  const [submitting, setSubmitting] = useState(false);

  const selectedRole = assignable.find((role) => role.code === roleCode);
  const effectiveScope: ScopeType = selectedRole?.global_only ? 'GLOBAL' : scopeType;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    try {
      const body: Record<string, unknown> = { role: roleCode, scope_type: effectiveScope };
      if (effectiveScope === 'BUSINESS_UNIT') {
        body.business_unit_id = businessUnitId;
      }
      await api.post<RoleGrant>(`/api/v1/users/${encodeURIComponent(user.id)}/roles`, body);
      onDone({ kind: 'success', message: `Role diberikan kepada ${user.display_name}.` });
    } catch (error) {
      onDone({ kind: 'error', error });
    } finally {
      setSubmitting(false);
    }
  }

  if (assignable.length === 0) {
    return <p className="text-xs text-slate-400">Tidak ada role yang dapat Anda berikan.</p>;
  }

  const idPrefix = `grant-${user.id}`;
  return (
    <form className="mt-3 grid gap-3 rounded-lg border border-white/10 bg-slate-950/40 p-3 md:grid-cols-4" onSubmit={submit}>
      <div>
        <label htmlFor={`${idPrefix}-role`} className={labelClass}>
          Role
        </label>
        <select
          id={`${idPrefix}-role`}
          className={inputClass}
          value={roleCode}
          onChange={(event) => setRoleCode(event.target.value)}
        >
          {assignable.map((role) => (
            <option key={role.code} value={role.code}>
              {role.name}
            </option>
          ))}
        </select>
      </div>
      <div>
        <label htmlFor={`${idPrefix}-scope`} className={labelClass}>
          Scope
        </label>
        <select
          id={`${idPrefix}-scope`}
          className={inputClass}
          value={effectiveScope}
          disabled={selectedRole?.global_only}
          onChange={(event) => setScopeType(event.target.value as ScopeType)}
        >
          <option value="BUSINESS_UNIT">Per unit bisnis</option>
          <option value="GLOBAL">Global (semua unit)</option>
        </select>
      </div>
      <div>
        <label htmlFor={`${idPrefix}-bu`} className={labelClass}>
          Unit bisnis
        </label>
        <select
          id={`${idPrefix}-bu`}
          className={inputClass}
          value={businessUnitId}
          disabled={effectiveScope === 'GLOBAL'}
          onChange={(event) => setBusinessUnitId(event.target.value)}
        >
          {me.business_units.map((unit) => (
            <option key={unit.id} value={unit.id}>
              {unit.name}
            </option>
          ))}
        </select>
      </div>
      <div className="flex items-end">
        <button type="submit" className={buttonClass.primary} disabled={submitting || !roleCode}>
          {submitting ? 'Menyimpan…' : 'Berikan role'}
        </button>
      </div>
    </form>
  );
}

function UserCard({
  user,
  roles,
  onChanged,
}: {
  user: User;
  roles: RoleDefinition[];
  onChanged: () => void;
}) {
  const me = useMe();
  const { hasGlobal } = useSession();
  const canManage = hasGlobal(PERMISSIONS.usersManage);
  const canAssign = hasGlobal(PERMISSIONS.rolesAssign);
  const canAssignPrivileged = hasGlobal(PERMISSIONS.rolesAssignPrivileged);
  const privilegedRoles = new Set(roles.filter((role) => role.requires_mfa).map((role) => role.code));
  const isSelf = user.id === me.user.id;
  const canRevokeGrant = (grant: RoleGrant) =>
    canAssign && !isSelf && (canAssignPrivileged || !privilegedRoles.has(grant.role));
  const [busy, setBusy] = useState(false);
  const [showGrant, setShowGrant] = useState(false);
  const [feedback, setFeedback] = useState<Feedback>(null);

  async function run<R>(action: () => Promise<R>, successMessage: (result: R) => string) {
    setBusy(true);
    setFeedback(null);
    try {
      const result = await action();
      setFeedback({ kind: 'success', message: successMessage(result) });
      onChanged();
    } catch (error) {
      setFeedback({ kind: 'error', error });
    } finally {
      setBusy(false);
    }
  }

  const userPath = `/api/v1/users/${encodeURIComponent(user.id)}`;

  return (
    <li className="py-4" data-testid="user-row">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <p className="font-medium text-white">{user.display_name}</p>
            <Chip tone={USER_STATUS_TONES[user.status]}>{USER_STATUS_LABELS[user.status]}</Chip>
            {isSelf ? <Chip tone="violet">Anda</Chip> : null}
          </div>
          <p className="text-xs text-slate-400">
            {user.email} · Login terakhir {formatDateTime(user.last_login_at)}
          </p>
          <ul className="mt-2 flex flex-wrap gap-2" aria-label={`Role ${user.display_name}`}>
            {user.roles.length === 0 ? <li className="text-xs text-slate-500">Belum ada role</li> : null}
            {user.roles.map((grant) => (
              <li key={grant.grant_id}>
                <Chip tone={grant.scope_type === 'GLOBAL' ? 'violet' : 'info'}>
                  {grant.role_name} · {grant.scope_type === 'GLOBAL' ? 'Global' : businessUnitName(me, grant.business_unit_id)}
                  {canRevokeGrant(grant) ? (
                    <button
                      type="button"
                      className="ml-1 rounded px-1 text-slate-300 hover:bg-white/10 hover:text-white"
                      aria-label={`Cabut role ${grant.role_name} dari ${user.display_name}`}
                      disabled={busy}
                      onClick={() =>
                        void run(
                          () => api.delete(`${userPath}/roles/${encodeURIComponent(grant.grant_id)}`),
                          () => 'Role dicabut.',
                        )
                      }
                    >
                      ×
                    </button>
                  ) : null}
                </Chip>
              </li>
            ))}
          </ul>
        </div>
        {!isSelf ? (
          <div className="flex flex-wrap gap-2">
            {canAssign ? (
              <button
                type="button"
                className={buttonClass.secondary}
                aria-expanded={showGrant}
                onClick={() => setShowGrant((value) => !value)}
              >
                {showGrant ? 'Tutup' : 'Beri role'}
              </button>
            ) : null}
            {canManage && user.status === 'ACTIVE' ? (
              <button
                type="button"
                className={buttonClass.secondary}
                disabled={busy}
                onClick={() =>
                  void run(
                    () => api.post<{ revoked: number }>(`${userPath}/sessions/revoke`),
                    (result) => `${result.revoked} sesi pengguna dicabut.`,
                  )
                }
              >
                Cabut semua sesi
              </button>
            ) : null}
            {canManage && user.status !== 'SUSPENDED' ? (
              <button
                type="button"
                className={buttonClass.danger}
                disabled={busy}
                onClick={() => void run(() => api.post<User>(`${userPath}/suspend`), () => 'Pengguna ditangguhkan.')}
              >
                Tangguhkan
              </button>
            ) : null}
            {canManage && user.status === 'SUSPENDED' ? (
              <button
                type="button"
                className={buttonClass.secondary}
                disabled={busy}
                onClick={() =>
                  void run(() => api.post<User>(`${userPath}/reactivate`), () => 'Pengguna diaktifkan kembali.')
                }
              >
                Aktifkan kembali
              </button>
            ) : null}
          </div>
        ) : null}
      </div>
      {showGrant && canAssign ? (
        <GrantRoleForm
          user={user}
          roles={roles}
          onDone={(result) => {
            setFeedback(result);
            if (result?.kind === 'success') {
              setShowGrant(false);
              onChanged();
            }
          }}
        />
      ) : null}
      {feedback ? (
        <div className="mt-3">
          <FeedbackBanner feedback={feedback} />
        </div>
      ) : null}
    </li>
  );
}

export function UsersView() {
  const { hasGlobal } = useSession();
  const canRead = hasGlobal(PERMISSIONS.usersRead);
  const canManage = hasGlobal(PERMISSIONS.usersManage);
  // keepPreviousData: reloading after an action must not unmount the cards (they hold the feedback).
  const users = useApiResource<{ items: User[] }>(canRead ? '/api/v1/users' : null, undefined, {
    keepPreviousData: true,
  });
  const roles = useApiResource<{ items: RoleDefinition[] }>(canRead ? '/api/v1/roles' : null);

  if (!canRead) {
    return (
      <>
        <PageHeader title="Pengguna & Role" />
        <Forbidden />
      </>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Pengguna & Role"
        description="Perubahan role dan status pengguna memerlukan verifikasi MFA terbaru dan langsung mencabut sesi pengguna terkait."
      />
      {canManage ? <InviteUserForm onInvited={users.reload} /> : null}
      <Panel title="Pengguna" titleId="users-heading">
        {users.error || roles.error ? (
          <ErrorBanner message={describeApiError(users.error ?? roles.error)} />
        ) : !users.data || !roles.data ? (
          <LoadingState label="Memuat pengguna…" />
        ) : users.data.items.length > 0 ? (
          <ul className="divide-y divide-white/5" aria-busy={users.loading}>
            {users.data.items.map((user) => (
              <UserCard key={user.id} user={user} roles={roles.data?.items ?? []} onChanged={users.reload} />
            ))}
          </ul>
        ) : (
          <EmptyState>Belum ada pengguna.</EmptyState>
        )}
      </Panel>
    </div>
  );
}

"""Canonical seed data mirroring supabase/seed.sql (exactly 10 help articles)."""

from __future__ import annotations

SEED_ARTICLES: list[dict] = [
    {
        "slug": "reset-password",
        "title": "How to Reset Your Password",
        "url": "https://help.acmecloud.example/articles/reset-password",
        "category": "account",
        "keywords": ["password", "reset", "forgot", "login", "locked", "email", "link", "expire", "resend"],
        "body": (
            "To reset your AcmeCloud password, go to https://app.acmecloud.example/forgot-password, "
            "enter the email address associated with your account, and click \"Send Reset Link\". "
            "You will receive an email within 1 to 2 minutes containing a one-time reset link. "
            "Reset links expire after 30 minutes for security. "
            "If you do not receive the email, check your spam or junk folder and wait 2 minutes before "
            "requesting a new link (maximum 5 requests per hour). "
            "Your new password must be at least 12 characters long and include uppercase, lowercase, a number, and a symbol. "
            "If your organization enforces Single Sign-On (SSO), password resets must be performed through your identity provider instead of AcmeCloud."
        ),
    },
    {
        "slug": "two-factor-auth",
        "title": "Setting Up Two-Factor Authentication (2FA)",
        "url": "https://help.acmecloud.example/articles/two-factor-auth",
        "category": "security",
        "keywords": ["2fa", "two-factor", "mfa", "authenticator", "totp", "backup codes", "security"],
        "body": (
            "To enable two-factor authentication (2FA), open Settings > Security > Two-Factor Authentication "
            "and click \"Enable 2FA\". Scan the QR code using an authenticator app such as Google Authenticator, "
            "Authy, or 1Password, then enter the 6-digit verification code. "
            "AcmeCloud generates 10 single-use backup codes—store them securely offline. "
            "If you lose your device, sign in with a backup code or contact your workspace admin to reset 2FA after identity verification."
        ),
    },
    {
        "slug": "billing-and-invoices",
        "title": "Managing Billing, Payment Methods, and Invoices",
        "url": "https://help.acmecloud.example/articles/billing-and-invoices",
        "category": "billing",
        "keywords": ["billing", "invoice", "receipt", "payment", "credit card", "tax", "vat", "pdf"],
        "body": (
            "Workspace Owners and Billing Admins can manage payment details under Settings > Billing. "
            "Click \"Update Payment Method\" to add or replace a credit card or ACH bank account. "
            "Past invoices are listed under Billing History and can be downloaded as PDF files with your company name and VAT/tax ID. "
            "To receive invoices automatically by email, add up to 5 recipients under Invoice Email Recipients. "
            "Failed payments are retried 3 times over 7 days before the account enters past-due status."
        ),
    },
    {
        "slug": "change-subscription-plan",
        "title": "Upgrading or Downgrading Your Plan",
        "url": "https://help.acmecloud.example/articles/change-subscription-plan",
        "category": "billing",
        "keywords": ["plan", "upgrade", "downgrade", "subscription", "starter", "pro", "enterprise", "seats", "proration"],
        "body": (
            "AcmeCloud offers Free, Starter, Pro, and Enterprise plans. "
            "To switch plans, go to Settings > Billing > Change Plan and choose your desired tier and billing cycle (monthly or annual). "
            "Upgrades take effect immediately and are prorated for the remainder of the billing cycle. "
            "Downgrades take effect at the start of the next billing cycle; no mid-cycle credit is issued for unused seats. "
            "Enterprise plans include SSO, dedicated support, and custom seat limits—contact sales to adjust Enterprise contracts."
        ),
    },
    {
        "slug": "cancel-subscription-refunds",
        "title": "Canceling Your Subscription and Refund Policy",
        "url": "https://help.acmecloud.example/articles/cancel-subscription-refunds",
        "category": "billing",
        "keywords": ["cancel", "cancellation", "refund", "charge", "money back", "close account"],
        "body": (
            "To cancel your subscription, go to Settings > Billing > Cancel Subscription and confirm. "
            "Your workspace stays active until the end of the current paid billing period, after which it automatically moves to the Free plan. "
            "Annual plans are eligible for a full refund within 14 days of the initial purchase or renewal. "
            "Monthly plans are non-refundable after the billing cycle begins, except in cases of verified duplicate charges."
        ),
    },
    {
        "slug": "invite-team-members",
        "title": "Inviting and Managing Team Members",
        "url": "https://help.acmecloud.example/articles/invite-team-members",
        "category": "workspace",
        "keywords": ["invite", "team", "member", "user", "role", "admin", "owner", "remove", "seat"],
        "body": (
            "To invite a teammate, navigate to Settings > Team > Invite Member, enter their email address, "
            "select a role (Viewer, Member, Billing Admin, or Admin), and click \"Send Invite\". "
            "Invitation links expire after 7 days and can be resent from the Pending Invites tab. "
            "Removing a member immediately revokes their access and frees up a paid seat for your next invitation. "
            "Only a Workspace Owner can transfer ownership or delete the workspace."
        ),
    },
    {
        "slug": "api-keys-and-webhooks",
        "title": "Creating API Keys and Configuring Webhooks",
        "url": "https://help.acmecloud.example/articles/api-keys-and-webhooks",
        "category": "developer",
        "keywords": ["api", "key", "token", "webhook", "signature", "hmac", "rate limit", "developer"],
        "body": (
            "Developers can create API keys under Settings > Developer > API Keys. "
            "Each key can be scoped to read-only or read-write permissions and is displayed only once upon creation—store it in an environment variable. "
            "Standard API rate limits are 60 requests per minute on Free, 300 on Starter, 1,200 on Pro, and custom on Enterprise. "
            "Webhooks deliver HTTPS POST events signed with an HMAC-SHA256 header (X-Acme-Signature) and retry up to 5 times with exponential backoff on non-2xx responses."
        ),
    },
    {
        "slug": "export-account-data",
        "title": "Exporting Your Account Data",
        "url": "https://help.acmecloud.example/articles/export-account-data",
        "category": "data",
        "keywords": ["export", "download", "backup", "csv", "json", "gdpr", "data archive"],
        "body": (
            "Workspace Owners can export account data from Settings > Data & Privacy > Export Data. "
            "Choose CSV for tabular records or JSON for a full machine-readable archive including projects, tickets, and audit logs. "
            "Exports are queued asynchronously and typically complete within 10 to 30 minutes depending on workspace size. "
            "You will receive a download link via email that remains valid for 48 hours."
        ),
    },
    {
        "slug": "mobile-app-sync",
        "title": "Troubleshooting Mobile App Login and Sync Issues",
        "url": "https://help.acmecloud.example/articles/mobile-app-sync",
        "category": "mobile",
        "keywords": ["mobile", "ios", "android", "app", "sync", "offline", "push", "notifications", "crash"],
        "body": (
            "If the AcmeCloud iOS or Android app fails to sign in or sync changes, first confirm you are running "
            "the latest app version from the App Store or Google Play. "
            "Pull down on the home screen to force a manual sync, then check Settings > Storage > Clear Cache if stale items persist. "
            "Push notification delays are usually resolved by toggling Notifications off and back on in your device system settings. "
            "Signing out and back in clears expired OAuth tokens without deleting synced server data."
        ),
    },
    {
        "slug": "account-security-sessions",
        "title": "Viewing Active Sessions and Securing a Compromised Account",
        "url": "https://help.acmecloud.example/articles/account-security-sessions",
        "category": "security",
        "keywords": ["session", "sign out", "revoke", "compromised", "hacked", "unauthorized", "suspicious", "devices"],
        "body": (
            "You can inspect every device currently signed in to your account under Settings > Security > Active Sessions. "
            "Each entry lists the browser or mobile app, approximate location, IP address, and last active timestamp. "
            "Click \"Revoke\" next to any unfamiliar device or click \"Sign Out of All Other Sessions\" to terminate all active tokens immediately. "
            "If you suspect unauthorized access, revoke all sessions, reset your password, enable 2FA, and rotate any active API keys."
        ),
    },
]

SEED_CUSTOMERS: list[dict] = [
    {
        "email": "alice@example.com",
        "full_name": "Alice Johnson",
        "plan": "pro",
        "billing_status": "active",
        "seats_limit": 25,
        "renewal_date": "2027-01-15",
    },
    {
        "email": "bob@example.com",
        "full_name": "Bob Smith",
        "plan": "starter",
        "billing_status": "active",
        "seats_limit": 5,
        "renewal_date": "2027-02-01",
    },
    {
        "email": "carol@example.com",
        "full_name": "Carol Davis",
        "plan": "enterprise",
        "billing_status": "active",
        "seats_limit": 250,
        "renewal_date": "2027-06-30",
    },
]

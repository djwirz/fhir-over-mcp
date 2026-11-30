#!/usr/bin/env bash
# Run once, by a person signed in to AWS and GitHub: `deploy/bootstrap.sh you@example.com`.
# Creates the budget alarm and the deploy roles, tells GitHub where they are, and makes the
# server's access token. Safe to run again; it keeps an existing token.
set -euo pipefail
cd "$(dirname "$0")/.."
email=${1:?usage: deploy/bootstrap.sh <email for the budget alarm> [monthly budget in USD]}
budget=${2:-5}
# Not the profile's region: Lambda's limit on copies is per region, so a flood against this
# public address can't use up what other projects in the account run on (ADR 0014).
region=${AWS_REGION:-us-east-2}
stack=fhir-over-mcp-bootstrap
token_file="$HOME/.fhir-over-mcp-token"

echo "AWS account $(aws sts get-caller-identity --query Account --output text), region $region"
echo "Budget alarm: \$$budget a month for the whole account, before credits."
read -r -p "Create the budget (in us-east-1), then an S3 bucket and two IAM roles? [y/N] " answer
[[ $answer == [yY] ]] || exit 1

# The alarm first: nothing else is made if it fails.
aws cloudformation deploy --region us-east-1 --stack-name fhir-over-mcp-budget \
  --template-file deploy/budget.yaml --no-fail-on-empty-changeset \
  --parameter-overrides "AlertEmail=$email" "MonthlyBudgetUsd=$budget"

# Make GitHub's OIDC provider only if the account lacks one, or this stack already owns it.
create=true
if aws cloudformation describe-stack-resource --region "$region" --stack-name "$stack" \
  --logical-resource-id GitHubProvider >/dev/null 2>&1; then
  create=true
elif aws iam list-open-id-connect-providers --output text |
  grep -q token.actions.githubusercontent.com; then
  create=false
fi

# Ask GitHub how it names this repository in its tokens: the role trusts exactly that.
repo=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
subject=$(gh api "repos/$repo/actions/oidc/customization/sub" --jq '.sub_claim_prefix // ""')
subject=${subject:-repo:$repo}

aws cloudformation deploy --region "$region" --stack-name "$stack" \
  --template-file deploy/bootstrap.yaml --capabilities CAPABILITY_IAM \
  --no-fail-on-empty-changeset \
  --parameter-overrides "CreateGitHubProvider=$create" "GitHubSubjectPrefix=$subject"

output() {
  aws cloudformation describe-stacks --region "$region" --stack-name "$stack" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}
gh variable set AWS_REGION --body "$region"
gh variable set AWS_DEPLOY_ROLE --body "$(output DeployRoleArn)"
gh variable set AWS_FUNCTION_ROLE --body "$(output FunctionRoleArn)"
gh variable set AWS_ARTIFACT_BUCKET --body "$(output ArtifactBucket)"
# Reserving 2 copies needs the region to keep 10 unreserved; a small account can't.
limit=$(aws lambda get-account-settings --region "$region" \
  --query AccountLimit.ConcurrentExecutions --output text)
if ((limit >= 12)); then reserved=2; else reserved=-1; fi
gh variable set RESERVED_CONCURRENCY --body "$reserved"

if [[ ! -s $token_file ]]; then
  (umask 077 && openssl rand -hex 32 >"$token_file")
fi
tr -d '\n' <"$token_file" | gh secret set MCP_TOKEN
echo "Done. The access token is in $token_file; don't paste it anywhere public."

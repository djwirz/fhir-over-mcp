#!/usr/bin/env bash
# Run once, by a person signed in to AWS and GitHub: `deploy/bootstrap.sh you@example.com`.
# Creates the budget alarm and the deploy roles, tells GitHub where they are, and makes the
# server's access token. Safe to run again; it keeps an existing token.
set -euo pipefail
cd "$(dirname "$0")/.."
email=${1:?usage: deploy/bootstrap.sh <email for the budget alarm> [monthly budget in USD]}
budget=${2:-5}
region=${AWS_REGION:-$(aws configure get region || true)}
region=${region:-us-east-1}
stack=fhir-over-mcp-bootstrap
token_file="$HOME/.fhir-over-mcp-token"

echo "AWS account $(aws sts get-caller-identity --query Account --output text), region $region"
echo "Budget alarm: \$$budget a month for the whole account."
read -r -p "Create the budget, an S3 bucket and two IAM roles there? [y/N] " answer
[[ $answer == [yY] ]] || exit 1

# Make GitHub's OIDC provider only if the account lacks one, or this stack already owns it.
create=true
if aws cloudformation describe-stack-resource --region "$region" --stack-name "$stack" \
  --logical-resource-id GitHubProvider >/dev/null 2>&1; then
  create=true
elif aws iam list-open-id-connect-providers --output text |
  grep -q token.actions.githubusercontent.com; then
  create=false
fi

aws cloudformation deploy --region "$region" --stack-name "$stack" \
  --template-file deploy/bootstrap.yaml --capabilities CAPABILITY_IAM \
  --parameter-overrides "AlertEmail=$email" "MonthlyBudgetUsd=$budget" \
  "CreateGitHubProvider=$create"

output() {
  aws cloudformation describe-stacks --region "$region" --stack-name "$stack" \
    --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" --output text
}
gh variable set AWS_REGION --body "$region"
gh variable set AWS_DEPLOY_ROLE --body "$(output DeployRoleArn)"
gh variable set AWS_FUNCTION_ROLE --body "$(output FunctionRoleArn)"
gh variable set AWS_ARTIFACT_BUCKET --body "$(output ArtifactBucket)"

if [[ ! -s $token_file ]]; then
  (umask 077 && openssl rand -hex 32 >"$token_file")
fi
tr -d '\n' <"$token_file" | gh secret set MCP_TOKEN
echo "Done. The access token is in $token_file; don't paste it anywhere public."

# =============================================================================
# GitHub Actions -> production rollout via AWS Systems Manager (CD).
#
# The deploy workflow assumes this role with the repo's OIDC identity and sends
# one SSM RunCommand to the application host (scripts/host-run.py). It can do
# only that: send AWS-RunShellScript to the one instance and read the result.
# No AWS keys, SSH key or vault password live in GitHub.
#
# Kept separate from github_oidc.tf (the optional ECR push role) so enabling CD
# does not require enabling ECR.
# =============================================================================

locals {
  enable_github_deploy = var.enable_github_deploy && var.github_repository != ""
  # GitHub's OIDC subject carries immutable numeric IDs
  # (`repo:owner@123/repo@456:ref:refs/heads/main`) unless disabled; the classic
  # form (`repo:owner/repo:ref:...`) is still accepted as a fallback.
  github_repository_parts = split("/", var.github_repository)
  github_repository_pattern = (
    length(local.github_repository_parts) == 2
    ? "${local.github_repository_parts[0]}@*/${local.github_repository_parts[1]}@*"
    : var.github_repository
  )
}

data "aws_iam_policy_document" "github_deploy_assume" {
  count = local.enable_github_deploy ? 1 : 0

  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [local.github_oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    # Accept both GitHub OIDC subject formats, locked to this repo and ref.
    condition {
      test     = "StringLike"
      variable = "token.actions.githubusercontent.com:sub"
      values = [
        "repo:${var.github_repository}:ref:${var.github_oidc_branch}",
        "repo:${local.github_repository_pattern}:ref:${var.github_oidc_branch}",
      ]
    }
  }
}

resource "aws_iam_role" "github_deploy" {
  count = local.enable_github_deploy ? 1 : 0

  name               = "${local.name}-github-deploy"
  assume_role_policy = data.aws_iam_policy_document.github_deploy_assume[0].json

  tags = { Name = "${local.name}-github-deploy" }
}

data "aws_iam_policy_document" "github_deploy_ssm" {
  count = local.enable_github_deploy ? 1 : 0

  statement {
    sid    = "SendRolloutCommand"
    effect = "Allow"

    actions = ["ssm:SendCommand"]

    resources = [
      # AWS-managed documents carry no account ID in their ARN.
      "arn:aws:ssm:${data.aws_region.current.name}::document/AWS-RunShellScript",
      "arn:aws:ec2:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:instance/${aws_instance.main.id}",
    ]
  }

  statement {
    sid    = "ReadRolloutCommand"
    effect = "Allow"

    actions = [
      "ssm:GetCommandInvocation",
      "ssm:ListCommandInvocations",
    ]

    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "github_deploy_ssm" {
  count = local.enable_github_deploy ? 1 : 0

  name   = "ssm-deploy"
  role   = aws_iam_role.github_deploy[0].id
  policy = data.aws_iam_policy_document.github_deploy_ssm[0].json
}

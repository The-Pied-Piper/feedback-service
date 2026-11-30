#!/usr/bin/env bash
# Build the production image and push it to this service's ECR repository: ./dev.sh push-image <dev|prod> <aws-account-id> [release-tag] [--jobs]
# Without --jobs it builds the web image (target prod, repository feedback-service-<env>); with --jobs the job runner image (target jobs, repository feedback-service-jobs-<env>).
# The image is tagged sha-<12-character commit id>. With a release tag (for example v1) the same image also gets that tag.
# Runs on the host and needs docker and the AWS CLI with credentials for that account in the usual AWS_* variables or profile.
source "$(dirname "$0")/../scripts/_lib.sh"
# (_lib.sh sets -euo pipefail: pipefail is what makes the login pipe below safe.)

# The repository is <name>-<environment> and uses immutable tags; the jobs image has its own repository.
SERVICE_NAME=feedback-service
REGION="${AWS_REGION:-ca-central-1}"

# --jobs may come anywhere after the first two arguments.
jobs_image=false
args=()
for arg in "$@"; do
    if [[ "$arg" == --jobs ]]; then jobs_image=true; else args+=("$arg"); fi
done
env_name="${args[0]:-}"
account_id="${args[1]:-}"
release_tag="${args[2]:-}"
if [[ "$env_name" != dev && "$env_name" != prod ]] || [[ ! "$account_id" =~ ^[0-9]{12}$ ]] || [[ ${#args[@]} -gt 3 ]]; then
    echo "usage: ./dev.sh push-image <dev|prod> <12-digit aws account id> [release tag such as v1] [--jobs]" >&2
    exit 2
fi
# Release tags (prefix v) are meant to be kept forever; build tags (prefix sha-) may be expired by a lifecycle rule.
if [[ -n "$release_tag" && ! "$release_tag" =~ ^v[0-9][0-9A-Za-z._-]{0,126}$ ]]; then
    echo "a release tag must be v and a number, then only letters, digits, dot, dash and underscore: $release_tag" >&2
    exit 2
fi
# The region ends up in the host name that receives the ECR password.
if [[ ! "$REGION" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]$ ]]; then
    echo "AWS_REGION does not look like an AWS region: $REGION" >&2
    exit 2
fi
if [[ -n "$(git status --porcelain)" ]]; then
    echo "refusing to push: the working tree has uncommitted changes, so the tag would not describe the image" >&2
    exit 1
fi

# The build tag names the commit (not a content hash).
tag="sha-$(git rev-parse --short=12 HEAD)"
registry="$account_id.dkr.ecr.$REGION.amazonaws.com"
if $jobs_image; then
    repository_name="$SERVICE_NAME-jobs-$env_name"
    docker_target=jobs
else
    repository_name="$SERVICE_NAME-$env_name"
    docker_target=prod
fi

digest=""
# Reads the digest of the image that carries the build tag; stops unless it is a real digest.
read_digest() {
    digest="$(aws ecr describe-images --region "$REGION" --repository-name "$repository_name" \
        --image-ids "imageTag=$tag" --query 'imageDetails[0].imageDigest' --output text)"
    if [[ ! "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "unexpected digest for $tag: $digest" >&2
        exit 1
    fi
}
# Adds the release tag to the image that already carries the build tag.
# Tags are immutable, so a release tag that exists must already point at this image.
add_release_tag() {
    [[ -n "$release_tag" ]] || return 0
    local existing manifest
    if existing="$(aws ecr describe-images --region "$REGION" --repository-name "$repository_name" \
        --image-ids "imageTag=$release_tag" --query 'imageDetails[0].imageDigest' --output text 2>&1)"; then
        if [[ "$existing" == "$digest" ]]; then
            echo "image $tag already has release tag $release_tag"
            return 0
        fi
        echo "release tag $release_tag already points at a different image ($existing); choose a new one" >&2
        return 1
    elif [[ "$existing" != *ImageNotFoundException* ]]; then
        echo "could not check $repository_name for release tag $release_tag: $existing" >&2
        return 1
    fi
    manifest="$(aws ecr batch-get-image --region "$REGION" --repository-name "$repository_name" \
        --image-ids "imageTag=$tag" --query 'images[0].imageManifest' --output text)"
    if [[ -z "$manifest" || "$manifest" == None ]]; then
        echo "could not read the manifest of $tag" >&2
        return 1
    fi
    # The digest makes ECR refuse a manifest that is not exactly this image.
    aws ecr put-image --region "$REGION" --repository-name "$repository_name" \
        --image-tag "$release_tag" --image-manifest "$manifest" --image-digest "$digest" >/dev/null
    echo "added release tag $release_tag to $tag ($digest)"
}
print_result() {
    # The digest lets the operator record exactly which image the tag names.
    echo "digest = \"$digest\""
    echo "image_tag = \"${release_tag:-$tag}\""
}

# Only "not found" means absent; any other error (credentials, region, no repository) stops here.
if found="$(aws ecr describe-images --region "$REGION" --repository-name "$repository_name" \
    --image-ids "imageTag=$tag" 2>&1)"; then
    echo "image $tag is already in $repository_name (pushed earlier, not by this run); nothing to push"
    read_digest
    add_release_tag
    print_result
    exit 0
elif [[ "$found" != *ImageNotFoundException* ]]; then
    echo "could not check $repository_name for image $tag: $found" >&2
    exit 1
fi

# The password goes straight from the AWS CLI to docker: never printed, never on a command line.
# Log out afterwards so the 12-hour token does not stay in the Docker credential store
# (this also drops any earlier login to the same registry).
trap 'docker logout "$registry" >/dev/null 2>&1 || true; docker logout public.ecr.aws >/dev/null 2>&1 || true' EXIT
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$registry"
# The Dockerfile copies one pinned file out of an image on public.ecr.aws. Pulling from there without
# signing in is limited per source address, and a shared CI runner can hit that limit ("429 Too Many
# Requests"). Signing in lifts it. ECR Public tokens come only from us-east-1, whatever the region above.
# If the sign-in fails (for example the role lacks ecr-public:GetAuthorizationToken or
# sts:GetServiceBearerToken) the build still runs as before, anonymously, and says so.
if public_password="$(aws ecr-public get-login-password --region us-east-1 2>/dev/null)" \
    && docker login --username AWS --password-stdin public.ecr.aws <<<"$public_password" >/dev/null; then
    echo "signed in to public.ecr.aws"
else
    echo "warning: could not sign in to public.ecr.aws; pulling anonymously, which may be rate limited" >&2
fi
unset public_password
# Build from the committed files only (git archive), so an ignored local file cannot end up in the image.
# Lambda on x86_64; provenance off so ECR gets a plain single image.
git archive HEAD | docker buildx build --platform linux/amd64 --target "$docker_target" --provenance=false --push \
    -t "$registry/$repository_name:$tag" -
echo "pushed $registry/$repository_name:$tag"
read_digest
add_release_tag
print_result

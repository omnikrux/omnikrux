import type { HowStep } from "../features/settings/page/HowToGet";

export const GUIDE = "https://omnikrux.com/docs/user/cloud";

/** Steps for the repo that keeps a copy of the code. Where a step cannot be confirmed it links to the maker's page. */
export const REPO: HowStep[] = [
  { text: "Make an empty repository on GitHub, GitLab or your own Git server, or choose one you already use. Copy its https address into the form." },
  { text: "Make an access token that may read and push to that one repository. OmniKrux commits there, so a read-only token fails.", link: ["GitHub: fine-grained tokens", "https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens"] },
  { text: "On GitLab choose the write_repository scope.", link: ["GitLab: personal access tokens", "https://docs.gitlab.com/user/profile/personal_access_tokens/"] },
  { text: "The folder is optional. Each environment gets its own folder inside it." },
];

/** Steps for moving a state to a bucket, by the kind of bucket. */
export const STATE_BUCKET: Record<string, HowStep[]> = {
  s3: [
    { text: "Make a bucket in the same AWS account and switch Bucket Versioning on, so an older state can be brought back.", link: ["AWS: create a bucket", "https://docs.aws.amazon.com/AmazonS3/latest/userguide/create-bucket-overview.html"] },
    { text: "Type its name and its region. The account's login must be able to read and write that bucket." },
  ],
  gcs: [
    { text: "Make a bucket in the same Google Cloud project and turn on Object Versioning.", link: ["Google: use Object Versioning", "https://docs.cloud.google.com/storage/docs/using-object-versioning"] },
    { text: "Type its name. The account's service account must be able to read and write objects in it." },
  ],
  oci: [
    { text: "Make a bucket in Object Storage. The namespace is shown in the tenancy details and on the bucket's Details tab.", link: ["Oracle: manage buckets", "https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/managingbuckets.htm"] },
    { text: "Type the namespace, the bucket's name and its region." },
  ],
  azurerm: [
    { text: "Make a storage account and a container in it, in the resource group you use.", link: ["Azure: create a container", "https://learn.microsoft.com/en-us/azure/storage/blobs/blob-containers-portal"] },
    { text: "Type the storage account, the container and the resource group." },
  ],
};

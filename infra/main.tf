terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.95"
    }
  }
}

variable "bucket_name" {
  type        = string
  description = "Globally unique bucket name for private study material"
}

resource "aws_s3_bucket" "notes" {
  bucket = var.bucket_name
  tags   = { Application = "recall" }
}

resource "aws_s3_bucket_public_access_block" "private" {
  bucket                  = aws_s3_bucket.notes.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "notes" {
  bucket = aws_s3_bucket.notes.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_iam_policy" "objects" {
  name_prefix = "recall-uploads-"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
      Resource = "${aws_s3_bucket.notes.arn}/*"
    }]
  })
}

output "bucket" {
  value = aws_s3_bucket.notes.id
}
output "policy_arn" {
  value = aws_iam_policy.objects.arn
}

# Implementation Plan: Smart Tagging

**Branch**: `002-smart-tagging` | **Date**: 2025-02-01 | **Spec**: [spec.md](./spec.md)

## Summary

Generate photo tags with Azure OpenAI vision and embeddings, and deploy the tagging
worker to Azure Container Apps with Bicep and GitHub Actions.

## Technical Context

**Language/Version**: Python 3.12
**Primary Dependencies**: openai SDK (Azure OpenAI), numpy
**Storage**: N/A (tags are returned to the albums service)
**Testing**: pytest
**Target Platform**: Azure Container Apps
**Project Type**: worker service

## Project Structure

```text
worker/
├── src/ai/
└── tests/
infra/
└── main.bicep
docs/
└── tagging.md
```

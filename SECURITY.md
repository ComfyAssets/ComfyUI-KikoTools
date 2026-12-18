# Security Policy

## Supported Versions

ComfyUI-KikoTools is actively maintained. We provide security updates for the following versions:

| Version | Supported          |
| ------- | ------------------ |
| 1.x.x   | :white_check_mark: |
| < 1.0   | :x:                |

## Reporting a Vulnerability

We take the security of ComfyUI-KikoTools seriously. If you believe you have found a security vulnerability, please report it to us as described below.

### How to Report

Please report security vulnerabilities by [opening a new issue](https://github.com/ComfyAssets/ComfyUI-KikoTools/issues/new) with the following:

- Use the title prefix `[SECURITY]`
- Provide a clear description of the vulnerability
- Include steps to reproduce the issue
- Specify the version(s) affected
- If possible, suggest a fix or mitigation

### What to Expect

- **Response Time**: We aim to acknowledge receipt within 48 hours
- **Investigation**: We will investigate and validate the reported vulnerability
- **Updates**: We will keep you informed about the progress
- **Resolution**: Once verified, we will work on a fix and release it as soon as possible
- **Credit**: We will acknowledge your contribution in the release notes (unless you prefer to remain anonymous)

### Scope

Security vulnerabilities in scope include:

- Code execution vulnerabilities in node implementations
- Path traversal or file system access issues
- API key or credential exposure
- Dependency vulnerabilities that affect the project
- Any issue that could compromise user data or system security

### Out of Scope

The following are generally not considered security vulnerabilities:

- Issues in ComfyUI core (report these to the ComfyUI project)
- Performance issues
- Bugs that don't have security implications
- Feature requests

## Security Best Practices

### What KikoTools can read and reach

ComfyUI has no login: anyone who can open its address can use every node and route. KikoTools limits what that gives access to:

- **Files.** Nodes and routes read only ComfyUI's input and output folders, its model folders, and the folders that the person who runs ComfyUI lists in `ComfyUI/user/kikotools/allowed_folders.txt`. Nothing in the browser or in a workflow can add a folder. Whole drives, home folders, network shares and mapped network drives are not accepted. See [Allowed folders](README.md#-allowed-folders).
- **Saved files.** They go to ComfyUI's output folder, or to its model folders for downloads.
- **Downloads.** The Model Downloader connects only to public internet addresses, also after a redirect.
  With a proxy, the address is checked before the proxy is asked, but the proxy looks up the name
  again and makes the connection. Set the proxy up to refuse addresses on your own network.

KikoTools ignores `allowed_folders.txt` when it lies inside ComfyUI's input, output or temp folder, because ComfyUI saves uploaded and generated files there. Keep `--user-directory` outside them.

When using ComfyUI-KikoTools:

- List only the folders you need in `allowed_folders.txt`
- Do not open ComfyUI's port to people you do not trust
- Keep your installation up to date
- Store API keys (like Gemini API keys) securely using environment variables
- Review generated files before sharing them
- Be cautious with custom prompts that might expose sensitive information

## Contact

For urgent security matters, you can also reach out to the maintainers directly through GitHub.

Thank you for helping keep ComfyUI-KikoTools secure!

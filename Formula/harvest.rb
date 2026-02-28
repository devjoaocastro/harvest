class Harvest < Formula
  include Language::Python::Virtualenv

  desc "Extract intelligence from any social media link"
  homepage "https://github.com/devjoaocastro/harvest"
  url "https://files.pythonhosted.org/packages/harvest-cli-0.1.0.tar.gz"
  sha256 "REPLACE_WITH_SHA256_AFTER_FIRST_PYPI_RELEASE"
  license "MIT"
  head "https://github.com/devjoaocastro/harvest.git", branch: "main"

  depends_on "python@3.12"
  depends_on "ffmpeg"

  resource "yt-dlp" do
    url "https://files.pythonhosted.org/packages/yt_dlp-2024.3.10.tar.gz"
    sha256 "PLACEHOLDER"
  end

  resource "faster-whisper" do
    url "https://files.pythonhosted.org/packages/faster_whisper-1.0.3.tar.gz"
    sha256 "PLACEHOLDER"
  end

  def install
    virtualenv_install_with_resources
  end

  test do
    system "#{bin}/harvest", "--version"
    system "#{bin}/harvest", "models"
  end
end

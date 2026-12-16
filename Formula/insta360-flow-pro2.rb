class Insta360FlowPro2 < Formula
  include Language::Python::Virtualenv

  desc "Control the Insta360 Flow 2 Pro gimbal over Bluetooth LE"
  homepage "https://github.com/utkinnyc/insta360-flow-pro2"
  url "https://files.pythonhosted.org/packages/22/ad/0e9df925e382d6a2a68f1a5b7909db34a899958ea6b41ad6ff0c315d66cf/insta360_flow_pro2-0.1.0.tar.gz"
  sha256 "0c1e99be256a72b99804d3f12344c2b2beac86ec8800f10a8374c1c986b1e34e"
  license "MIT"

  depends_on :macos
  depends_on "python@3.15"

  # bleak 3.1 builds with uv_build, which needs Rust from source; 3.0.0 is pure Python.
  resource "bleak" do
    url "https://files.pythonhosted.org/packages/a6/a1/dc0201219279721a9630d04b0176d3f99d4734c460509b514bc02800e492/bleak-3.0.0.tar.gz"
    sha256 "125f7e25577b0be475d27f2e2ad36515409de6cc15b8bfc0441500cf78d94a60"
  end

  resource "pyobjc-core" do
    url "https://files.pythonhosted.org/packages/36/5f/b14b6b66a38f628af7a0983728f8d7360f17b68075bcd86631872aa7bb71/pyobjc_core-13.1.tar.gz"
    sha256 "fd73c9020389c325d2045992134a8d89f8f554b46084c8ff36fe05a54bc9996e"
  end

  resource "pyobjc-framework-cocoa" do
    url "https://files.pythonhosted.org/packages/8d/f9/20f550e334092a7e762fc9a9e8214ea4750b622c08b594c20782910daa31/pyobjc_framework_cocoa-13.1.tar.gz"
    sha256 "2f373dedbfffc236ed2f6278b45ea5f053940e621a486b2e9f4d23a06b06ba22"
  end

  resource "pyobjc-framework-corebluetooth" do
    url "https://files.pythonhosted.org/packages/58/bb/ceadd2f642b1bf66ba84aaa6b93a93a849efd53bda71681be021239a28d9/pyobjc_framework_corebluetooth-13.1.tar.gz"
    sha256 "60de5e6818c9450f27a6526132698fc0c1a06cb88c83858a227bdd00b2009214"
  end

  resource "pyobjc-framework-libdispatch" do
    url "https://files.pythonhosted.org/packages/aa/6c/53da55ff4f20be25218eb74c2cc8cb38d0f0043fda56eee6904db42663dc/pyobjc_framework_libdispatch-13.1.tar.gz"
    sha256 "a6b83be8295de0f0391006ab113100a3a1564b115bc41230794dbadcfd06a475"
  end

  def install
    virtualenv_install_with_resources
  end

  test do
    assert_match version.to_s, shell_output("#{bin}/insta360-flow-pro2 --version")
    system libexec/"bin/python", "-c", "import insta360_flow_pro2, bleak"
  end
end

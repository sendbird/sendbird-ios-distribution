Pod::Spec.new do |s|
	s.name = "MessageTemplateRenderer"
	s.version = "1.0.0"
	s.summary = "Sendbird Message Template renderer"
	s.description = "MessageTemplateRenderer renders Sendbird Message Templates. It does not depend on SendbirdChatSDK."
	s.homepage = "https://sendbird.com"
	s.documentation_url = 'https://sendbird.com/docs/uikit'
	s.license = { :type => 'Commercial', :file => 'MessageTemplateRenderer/LICENSE.md' }
	s.authors = {
	"Tez" => "tez.park@sendbird.com",
	"Celine" => "celine.moon@senrbid.com",
	"Damon" => "damon.park@sendbird.com",
	"Jed" => "jed.gyeong@sendbird.com",
	"Young" => "young.hwang@sendbird.com",
	"Kai" => "kai.lee@sendbird.com"
  	}
	s.platform = :ios, "13.0"
	s.source = { :http => "https://github.com/sendbird/sendbird-ios-distribution/releases/download/MessageTemplateRenderer-v#{s.version}/MessageTemplateRenderer.zip", :sha1 => "cf6a49ec4b47b336f0048ab51df0a105d819ccf9" }
	s.ios.vendored_frameworks = 'MessageTemplateRenderer/MessageTemplateRenderer.xcframework'
	s.ios.frameworks = ["UIKit", "Foundation", "AVFoundation"]
	s.requires_arc = true
	s.ios.library = "icucore"
end
